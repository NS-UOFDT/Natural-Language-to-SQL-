from __future__ import annotations

import datetime
import re
import time
from decimal import Decimal
from typing import Any, Dict, List, Optional, Set

from ollama import Client

from app.agent.intent import answer_without_sql
from app.agent.joins import find_bad_join
from app.agent.tools import EXECUTE_SQL_TOOL, ToolPayload, extract_tool_payload
from app.config import get_settings
from app.db.introspection import format_schema_for_prompt, get_schema_metadata
from app.db.registry import DataSourceRecord, execute_source_query
from app.security.sql_validator import (
    RestrictedTableError,
    SQLSecurityError,
    SQLSyntaxError,
    SQLValidator,
    UnknownTableError,
)
from app.telemetry.logger import log_execution

_MISSING_COL_RE = re.compile(
    r'column "?([a-zA-Z0-9_]+\.)?([a-zA-Z0-9_]+)"? does not exist',
    re.IGNORECASE,
)


def _serialize_value(val: Any) -> Any:
    if isinstance(val, Decimal):
        return float(val)
    if isinstance(val, (datetime.date, datetime.datetime)):
        return val.isoformat()
    return val


def _infer_chart_config(
    columns: List[str],
    rows: List[Dict[str, Any]],
    requested_type: str,
    x_axis: Optional[str],
    y_axis: Optional[str],
) -> Dict[str, Optional[str]]:
    if not rows or len(columns) < 2:
        return {"type": "table", "x_axis": None, "y_axis": None}

    sample = rows[0]
    numeric_cols = [
        c
        for c in columns
        if isinstance(sample.get(c), (int, float)) and not isinstance(sample.get(c), bool)
    ]
    non_numeric_cols = [c for c in columns if c not in numeric_cols]

    final_x = (
        x_axis
        if x_axis in columns
        else (non_numeric_cols[0] if non_numeric_cols else columns[0])
    )
    final_y = (
        y_axis if y_axis in numeric_cols else (numeric_cols[0] if numeric_cols else None)
    )

    if not final_y:
        return {"type": "table", "x_axis": None, "y_axis": None}

    final_type = requested_type
    if len(rows) == 1:
        final_type = "table"
    elif final_type == "table":
        final_type = "bar"

    return {"type": final_type, "x_axis": final_x, "y_axis": final_y}


def _name_candidates(raw_name: str) -> Set[str]:
    lowered = raw_name.lower()
    candidates: Set[str] = {lowered}
    if lowered.endswith("ies") and len(lowered) > 3:
        candidates.add(f"{lowered[:-3]}y")
    if lowered.endswith("es") and len(lowered) > 2:
        candidates.add(lowered[:-2])
    if lowered.endswith("s") and len(lowered) > 1:
        candidates.add(lowered[:-1])
    return candidates


class SQLCopilot:
    def __init__(self) -> None:
        self.settings = get_settings()
        self.client = Client(
            host=self.settings.ollama_host,
            timeout=self.settings.ollama_timeout_seconds,
        )
        self._schema_cache: Dict[str, Dict[str, Any]] = {}
        self._schema_prompt_cache: Dict[str, str] = {}

    def clear_source_cache(self, source_id: str) -> None:
        self._schema_cache.pop(source_id, None)
        self._schema_prompt_cache.pop(source_id, None)

    def get_schema(
        self,
        source: DataSourceRecord,
        refresh: bool = False,
    ) -> Dict[str, Any]:
        if refresh or source.source_id not in self._schema_cache:
            schema = get_schema_metadata(source)
            self._schema_cache[source.source_id] = schema
            self._schema_prompt_cache[source.source_id] = format_schema_for_prompt(schema)
        return self._schema_cache[source.source_id]

    def _build_pg_error_hint(self, source_id: str, pg_error: str) -> str:
        schema = self._schema_cache.get(source_id)
        match = _MISSING_COL_RE.search(pg_error)
        if not match or not schema:
            return (
                "Verify every table alias, column name, JOIN condition, and GROUP BY clause."
            )

        missing = match.group(2).lower()
        owners: List[str] = []
        for tbl_name, meta in schema["tables"].items():
            col_names = {c["name"].lower() for c in meta["columns"]}
            if missing in col_names:
                owners.append(tbl_name)

        if owners:
            return (
                f"Column '{missing}' exists in table(s): {', '.join(owners)}. "
                "Add the required JOIN using the foreign key shown in the DDL."
            )
        return (
            f"'{missing}' is not a column in any allowlisted table. "
            "If it is a text filter value, wrap it in single quotes, not double quotes."
        )

    def _build_unknown_table_hint(self, source_id: str, table_name: str) -> str:
        schema = self._schema_cache.get(source_id) or {}
        tables = schema.get("tables", {})
        allowed_list = ", ".join(sorted(tables.keys())) or "(none)"

        candidates = _name_candidates(table_name)
        matches: List[str] = []
        for tbl_name, meta in sorted(tables.items()):
            for col in meta.get("columns", []):
                col_name = str(col["name"])
                if col_name.lower() in candidates:
                    matches.append(f"{tbl_name}.{col_name}")

        if matches:
            return (
                f"Allowed tables are: {allowed_list}. "
                f"Column(s) matching '{table_name}' already exist directly on: "
                f"{', '.join(matches)}. Do not invent a lookup table."
            )
        return (
            f"Allowed tables are: {allowed_list}. "
            f"Only rewrite using those tables if '{table_name}' was a mistake; "
            "otherwise refuse in plain text."
        )

    @staticmethod
    def _append_retry_feedback(
        messages: List[Dict[str, Any]],
        payload: ToolPayload,
        feedback: str,
    ) -> None:
        if payload.used_tool_call:
            messages.append(
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "function": {
                                "name": "execute_sql",
                                "arguments": {"sql": payload.sql},
                            }
                        }
                    ],
                }
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_name": "execute_sql",
                    "content": feedback,
                }
            )
        else:
            messages.append({"role": "assistant", "content": payload.sql})
            messages.append({"role": "user", "content": feedback})

    @staticmethod
    def _build_blocked_response(
        start_time: float,
        source: DataSourceRecord,
        user_prompt: str,
        sql_text: Optional[str],
        error_msg: str,
        explanation: str,
        attempt: int,
        attempt_trace: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        latency_ms = int((time.perf_counter() - start_time) * 1000)
        log_id = log_execution(
            user_prompt=user_prompt,
            generated_sql=sql_text,
            status="blocked",
            error_message=error_msg,
            retry_count=attempt,
            latency_ms=latency_ms,
        )
        return {
            "status": "blocked",
            "source_id": source.source_id,
            "source_name": source.display_name,
            "log_id": log_id,
            "prompt": user_prompt,
            "sql": sql_text,
            "explanation": explanation,
            "referenced_tables": [],
            "columns": [],
            "rows": [],
            "row_count": 0,
            "chart": {"type": "table", "x_axis": None, "y_axis": None},
            "retry_count": attempt,
            "latency_ms": latency_ms,
            "error": error_msg,
            "attempts": attempt_trace,
        }

    @staticmethod
    def _build_info_response(
        start_time: float,
        source: DataSourceRecord,
        user_prompt: str,
        message: str,
    ) -> Dict[str, Any]:
        return {
            "status": "info",
            "source_id": source.source_id,
            "source_name": source.display_name,
            "log_id": None,
            "prompt": user_prompt,
            "sql": None,
            "explanation": message,
            "referenced_tables": [],
            "columns": [],
            "rows": [],
            "row_count": 0,
            "chart": {"type": "table", "x_axis": None, "y_axis": None},
            "retry_count": 0,
            "latency_ms": int((time.perf_counter() - start_time) * 1000),
            "error": None,
            "attempts": [],
        }

    def _build_system_prompt(self, source: DataSourceRecord) -> str:
        schema = self.get_schema(source)
        schema_ddl = self._schema_prompt_cache[source.source_id]
        table_map = schema.get("tables", {})
        allowed_names = sorted(table_map.keys())
        allowed_summary = ", ".join(allowed_names) if allowed_names else "(none)"

        rules = [
            f"1. ONLY these {len(allowed_names)} table(s) exist: {allowed_summary}. "
            "Do NOT invent lookup tables—use columns directly on their owning table.",
            "2. Only reference columns defined inside the CREATE TABLE blocks above; JOIN tables via REFERENCES.",
            "3. Wrap string literals in SINGLE quotes, never double quotes.",
            "4. Use clear lowercase snake_case aliases for computed columns.",
            "5. Choose chart_type: 'line' for dates/months, 'bar' for category comparisons, "
            "'pie' for <=6 share slices, or 'table' for detail rows.",
            "6. Never modify data, invent tables, or query system catalogs.",
        ]

        prompt = (
            "You are a PostgreSQL Business Intelligence assistant. "
            "For a question about the data, call the `execute_sql` tool (exact lowercase name) "
            "with a single valid PostgreSQL SELECT query using ONLY the DDL schema below. "
            "If the message is unclear or is not about this data, do not call the tool; "
            "reply in one short sentence.\n\n"
            f"{schema_ddl}\n\n"
            "Rules:\n" + "\n".join(rules)
        )

        if {"customers", "orders", "order_items", "products"}.issubset(table_map.keys()):
            prompt += (
                "\n\nExamples:\n"
                "- Count orders by customer segment:\n"
                "  SELECT c.segment, COUNT(o.order_id) AS order_count "
                "FROM orders o JOIN customers c ON o.customer_id = c.customer_id "
                "GROUP BY c.segment ORDER BY order_count DESC;\n"
                "- Units sold by product category for completed orders:\n"
                "  SELECT p.category, SUM(oi.quantity) AS units_sold "
                "FROM order_items oi JOIN orders o ON oi.order_id = o.order_id "
                "JOIN products p ON oi.product_id = p.product_id "
                "WHERE o.status = 'completed' GROUP BY p.category ORDER BY units_sold DESC;"
            )

        return prompt

    def run(self, source: DataSourceRecord, user_prompt: str) -> Dict[str, Any]:
        start_time = time.perf_counter()

        # Per-request deterministic firewall built strictly from server-side registry
        validator = SQLValidator(
            allowed_tables=source.allowed_tables,
            allowed_schemas=frozenset({"", source.schema_name}),
            restricted_tables=source.restricted_tables,
        )

        answer = answer_without_sql(
            user_prompt, self.get_schema(source).get("tables", {})
        )
        if answer:
            return self._build_info_response(start_time, source, user_prompt, answer)

        messages: List[Dict[str, Any]] = [
            {"role": "system", "content": self._build_system_prompt(source)},
            {"role": "user", "content": user_prompt},
        ]

        attempt_trace: List[Dict[str, Any]] = []
        seen_failed_sql: Set[str] = set()
        seen_unknown_tables: Set[str] = set()
        unknown_table_retries = 0
        last_blocked_reason: Optional[str] = None
        last_sql: Optional[str] = None
        last_error: Optional[str] = None
        last_hint = ""
        max_attempts = self.settings.max_retries + 1

        for attempt in range(max_attempts):
            try:
                response = self.client.chat(
                    model=self.settings.ollama_model,
                    messages=messages,
                    tools=[EXECUTE_SQL_TOOL],
                    keep_alive="15m",
                    options={
                        "temperature": 0 if attempt == 0 else 0.2,
                        "num_ctx": 2048,
                        "num_predict": 320,
                    },
                )
            except Exception as exc:
                last_error = f"Ollama inference error: {exc}"
                attempt_trace.append(
                    {
                        "attempt": attempt + 1,
                        "stage": "llm",
                        "status": "error",
                        "detail": last_error,
                    }
                )
                break

            message = getattr(response, "message", None)
            if message is None and isinstance(response, dict):
                message = response.get("message")

            payload = extract_tool_payload(message)
            if payload is None:
                raw_text = (
                    getattr(message, "content", None)
                    or (message.get("content") if isinstance(message, dict) else "")
                    or ""
                ).strip()

                if last_blocked_reason is not None:
                    attempt_trace.append(
                        {
                            "attempt": attempt + 1,
                            "stage": "ast_validator",
                            "status": "blocked",
                            "detail": raw_text[:300] or last_blocked_reason,
                        }
                    )
                    return self._build_blocked_response(
                        start_time=start_time,
                        source=source,
                        user_prompt=user_prompt,
                        sql_text=last_sql,
                        error_msg=last_blocked_reason,
                        explanation=raw_text[:250]
                        or "Blocked by deterministic SQL security guardrail.",
                        attempt=attempt,
                        attempt_trace=attempt_trace,
                    )

                # A plain-text reply with no SQL in it means there is nothing to run.
                # Don't force a query, and don't show model text that could invent figures.
                if raw_text and not re.search(r"\bselect\b|execute_sql", raw_text, re.I):
                    return self._build_info_response(
                        start_time,
                        source,
                        user_prompt,
                        "I didn't run a query because I couldn't tell what data you want. "
                        "Try naming the table or figure, or ask 'what tables do we have?'.",
                    )

                last_error = "Model did not return a SQL query via execute_sql."
                attempt_trace.append(
                    {
                        "attempt": attempt + 1,
                        "stage": "tool_parse",
                        "status": (
                            "retry" if attempt < self.settings.max_retries else "failed"
                        ),
                        "detail": raw_text[:400] or last_error,
                    }
                )
                messages.append({"role": "assistant", "content": raw_text or ""})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "You must call the `execute_sql` tool with a single valid "
                            "PostgreSQL SELECT query answering the question."
                        ),
                    }
                )
                continue

            last_sql = payload.sql

            try:
                validation = validator.validate_and_sanitize(payload.sql)
            except RestrictedTableError as exc:
                error_msg = str(exc)
                attempt_trace.append(
                    {
                        "attempt": attempt + 1,
                        "stage": "ast_validator",
                        "status": "blocked",
                        "sql": payload.sql,
                        "detail": error_msg,
                    }
                )
                return self._build_blocked_response(
                    start_time=start_time,
                    source=source,
                    user_prompt=user_prompt,
                    sql_text=payload.sql,
                    error_msg=error_msg,
                    explanation="Blocked by deterministic SQL security guardrail.",
                    attempt=attempt,
                    attempt_trace=attempt_trace,
                )
            except UnknownTableError as exc:
                error_msg = str(exc)
                can_retry = (
                    unknown_table_retries < 1
                    and exc.table_name not in seen_unknown_tables
                    and attempt < self.settings.max_retries
                )
                if not can_retry:
                    attempt_trace.append(
                        {
                            "attempt": attempt + 1,
                            "stage": "ast_validator",
                            "status": "blocked",
                            "sql": payload.sql,
                            "detail": error_msg,
                        }
                    )
                    return self._build_blocked_response(
                        start_time=start_time,
                        source=source,
                        user_prompt=user_prompt,
                        sql_text=payload.sql,
                        error_msg=error_msg,
                        explanation="Blocked by deterministic SQL security guardrail.",
                        attempt=attempt,
                        attempt_trace=attempt_trace,
                    )

                unknown_table_retries += 1
                seen_unknown_tables.add(exc.table_name)
                last_blocked_reason = error_msg
                last_error = error_msg
                hint = self._build_unknown_table_hint(source.source_id, exc.table_name)
                last_hint = hint
                attempt_trace.append(
                    {
                        "attempt": attempt + 1,
                        "stage": "ast_validator",
                        "status": "retry",
                        "sql": payload.sql,
                        "detail": f"{error_msg} | Hint: {hint}",
                    }
                )
                feedback = (
                    f"Validator rejected query: {error_msg} {hint} "
                    "Call `execute_sql` again with a corrected SELECT query using ONLY allowlisted tables, "
                    "or reply in plain text refusing if the user requested unavailable data."
                )
                self._append_retry_feedback(messages, payload, feedback)
                continue
            except SQLSyntaxError as exc:
                error_msg = str(exc)[:300]
                last_error = error_msg
                final = attempt >= self.settings.max_retries
                attempt_trace.append(
                    {
                        "attempt": attempt + 1,
                        "stage": "sql_syntax",
                        "status": "failed" if final else "retry",
                        "sql": payload.sql,
                        "detail": error_msg,
                    }
                )
                if final:
                    break
                self._append_retry_feedback(
                    messages,
                    payload,
                    f"The SQL is not valid PostgreSQL ({error_msg}). "
                    "Write one complete SELECT; put text values in single quotes.",
                )
                continue
            except SQLSecurityError as exc:
                error_msg = str(exc)
                attempt_trace.append(
                    {
                        "attempt": attempt + 1,
                        "stage": "ast_validator",
                        "status": "blocked",
                        "sql": payload.sql,
                        "detail": error_msg,
                    }
                )
                return self._build_blocked_response(
                    start_time=start_time,
                    source=source,
                    user_prompt=user_prompt,
                    sql_text=payload.sql,
                    error_msg=error_msg,
                    explanation="Blocked by deterministic SQL security guardrail.",
                    attempt=attempt,
                    attempt_trace=attempt_trace,
                )

            if (
                validation.safe_sql in seen_failed_sql
                and attempt < self.settings.max_retries
            ):
                last_error = "Model repeated the previously failed SQL query."
                attempt_trace.append(
                    {
                        "attempt": attempt + 1,
                        "stage": "retry_guard",
                        "status": "retry",
                        "sql": validation.safe_sql,
                        "detail": last_error,
                    }
                )
                hint_suffix = f" Hint: {last_hint}" if last_hint else ""
                self._append_retry_feedback(
                    messages,
                    payload,
                    (
                        "You repeated the exact same broken query. "
                        f"Write a DIFFERENT valid SELECT query.{hint_suffix}"
                    ),
                )
                continue

            join_error = find_bad_join(
                validation.safe_sql, self.get_schema(source).get("tables", {})
            )
            if join_error:
                last_error = join_error
                last_hint = join_error
                attempt_trace.append(
                    {
                        "attempt": attempt + 1,
                        "stage": "join_check",
                        "status": (
                            "retry" if attempt < self.settings.max_retries else "failed"
                        ),
                        "sql": validation.safe_sql,
                        "detail": join_error,
                    }
                )
                self._append_retry_feedback(
                    messages, payload, f"{join_error} Fix the SQL and call `execute_sql` again."
                )
                continue

            try:
                columns, raw_rows = execute_source_query(source, validation.safe_sql)
            except Exception as exc:
                pg_error = str(exc).strip().splitlines()[0]
                hint = self._build_pg_error_hint(source.source_id, pg_error)
                duplicate_note = (
                    " Do NOT repeat that exact SQL query again."
                    if validation.safe_sql in seen_failed_sql
                    else ""
                )
                seen_failed_sql.add(validation.safe_sql)
                last_error = pg_error
                last_hint = hint
                attempt_trace.append(
                    {
                        "attempt": attempt + 1,
                        "stage": "postgres",
                        "status": (
                            "retry" if attempt < self.settings.max_retries else "failed"
                        ),
                        "sql": validation.safe_sql,
                        "detail": f"{pg_error} | Hint: {hint}",
                    }
                )
                feedback = (
                    f"PostgreSQL error: {pg_error}. {hint}{duplicate_note} "
                    "Fix the SQL and call `execute_sql` again."
                )
                self._append_retry_feedback(messages, payload, feedback)
                continue

            rows = [
                {col: _serialize_value(row.get(col)) for col in columns}
                for row in raw_rows
            ]
            chart = _infer_chart_config(
                columns=columns,
                rows=rows,
                requested_type=payload.chart_type,
                x_axis=payload.x_axis,
                y_axis=payload.y_axis,
            )
            latency_ms = int((time.perf_counter() - start_time) * 1000)
            attempt_trace.append(
                {
                    "attempt": attempt + 1,
                    "stage": "postgres",
                    "status": "success",
                    "sql": validation.safe_sql,
                    "detail": f"Returned {len(rows)} rows.",
                }
            )
            log_id = log_execution(
                user_prompt=user_prompt,
                generated_sql=validation.safe_sql,
                status="success",
                error_message=None,
                retry_count=attempt,
                latency_ms=latency_ms,
            )
            return {
                "status": "success",
                "source_id": source.source_id,
                "source_name": source.display_name,
                "log_id": log_id,
                "prompt": user_prompt,
                "sql": validation.safe_sql,
                "explanation": payload.explanation,
                "referenced_tables": sorted(validation.referenced_tables),
                "columns": columns,
                "rows": rows,
                "row_count": len(rows),
                "chart": chart,
                "retry_count": attempt,
                "latency_ms": latency_ms,
                "error": None,
                "attempts": attempt_trace,
            }

        latency_ms = int((time.perf_counter() - start_time) * 1000)
        retry_count = max(len(attempt_trace) - 1, 0)
        log_id = log_execution(
            user_prompt=user_prompt,
            generated_sql=last_sql,
            status="failed",
            error_message=last_error,
            retry_count=retry_count,
            latency_ms=latency_ms,
        )
        return {
            "status": "failed",
            "source_id": source.source_id,
            "source_name": source.display_name,
            "log_id": log_id,
            "prompt": user_prompt,
            "sql": last_sql,
            "explanation": "Could not produce a valid executable query within the retry limit.",
            "referenced_tables": [],
            "columns": [],
            "rows": [],
            "row_count": 0,
            "chart": {"type": "table", "x_axis": None, "y_axis": None},
            "retry_count": retry_count,
            "latency_ms": latency_ms,
            "error": last_error,
            "attempts": attempt_trace,
        }