from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

VALID_CHART_TYPES = {"bar", "line", "area", "pie", "table"}

EXECUTE_SQL_TOOL: Dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "execute_sql",
        "description": (
            "Execute a single read-only PostgreSQL SELECT query against the "
            "allowlisted analytics schema and specify how to visualize the result."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "sql": {
                    "type": "string",
                    "description": "A single valid PostgreSQL SELECT query.",
                },
                "explanation": {
                    "type": "string",
                    "description": "One short sentence explaining what this query answers.",
                },
                "chart_type": {
                    "type": "string",
                    "enum": ["bar", "line", "area", "pie", "table"],
                    "description": "Best visualization type for the result shape.",
                },
                "x_axis": {
                    "type": "string",
                    "description": "Output column alias to use on the X-axis or category.",
                },
                "y_axis": {
                    "type": "string",
                    "description": "Numeric output column alias to plot on the Y-axis.",
                },
            },
            "required": ["sql"],
        },
    },
}

_SQL_FENCE_RE = re.compile(r"```(sql|json)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)
_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)


@dataclass
class ToolPayload:
    sql: str
    explanation: str
    chart_type: str
    x_axis: Optional[str]
    y_axis: Optional[str]
    used_tool_call: bool


def _clean_chart_type(value: Any) -> str:
    candidate = str(value or "table").strip().lower()
    return candidate if candidate in VALID_CHART_TYPES else "table"


def _clean_optional_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() == "null":
        return None
    return text


def _build_payload(data: Dict[str, Any], used_tool_call: bool) -> Optional[ToolPayload]:
    raw_sql = str(data.get("sql") or "").strip()
    if not raw_sql:
        return None
    return ToolPayload(
        sql=raw_sql,
        explanation=str(data.get("explanation") or "").strip(),
        chart_type=_clean_chart_type(data.get("chart_type")),
        x_axis=_clean_optional_str(data.get("x_axis")),
        y_axis=_clean_optional_str(data.get("y_axis")),
        used_tool_call=used_tool_call,
    )


def _extract_from_dict(
    parsed: Dict[str, Any],
    used_tool_call: bool,
) -> Optional[ToolPayload]:
    if "sql" in parsed:
        return _build_payload(parsed, used_tool_call=used_tool_call)

    fn_name = str(parsed.get("name") or "").strip().lower()
    if fn_name == "execute_sql":
        nested = parsed.get("parameters") or parsed.get("arguments")
        if isinstance(nested, str):
            try:
                nested = json.loads(nested)
            except json.JSONDecodeError:
                nested = None
        if isinstance(nested, dict):
            return _build_payload(nested, used_tool_call=used_tool_call)

    return None


def _parse_json_candidates(text: str, fence_body: Optional[str]) -> List[Dict[str, Any]]:
    sources: List[str] = []
    if fence_body:
        sources.append(fence_body)
    sources.append(text)
    obj_match = _JSON_OBJECT_RE.search(text)
    if obj_match:
        sources.append(obj_match.group(0).strip())

    results: List[Dict[str, Any]] = []
    for candidate in sources:
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                results.append(parsed)
                continue
        except json.JSONDecodeError:
            pass

        # Small models often write ""month"" instead of 'month' inside the JSON string.
        try:
            parsed = json.loads(candidate.replace('""', "'"))
            if isinstance(parsed, dict):
                results.append(parsed)
                continue
        except json.JSONDecodeError:
            pass

        brace_idx = candidate.find("{")
        if brace_idx != -1:
            try:
                parsed, _ = json.JSONDecoder().raw_decode(candidate[brace_idx:])
                if isinstance(parsed, dict):
                    results.append(parsed)
            except json.JSONDecodeError:
                pass

    return results


def extract_tool_payload(message: Any) -> Optional[ToolPayload]:
    """Extract SQL and chart hints from an Ollama response message."""
    tool_calls = getattr(message, "tool_calls", None)
    if tool_calls is None and isinstance(message, dict):
        tool_calls = message.get("tool_calls")

    if tool_calls:
        for tc in tool_calls:
            fn = getattr(tc, "function", None)
            if fn is None and isinstance(tc, dict):
                fn = tc.get("function")
            if fn is None:
                continue

            raw_name = getattr(fn, "name", None)
            if raw_name is None and isinstance(fn, dict):
                raw_name = fn.get("name")
            if str(raw_name or "").strip().lower() != "execute_sql":
                continue

            raw_args = getattr(fn, "arguments", None)
            if raw_args is None and isinstance(fn, dict):
                raw_args = fn.get("arguments")

            if isinstance(raw_args, str):
                try:
                    raw_args = json.loads(raw_args)
                except json.JSONDecodeError:
                    continue

            if isinstance(raw_args, dict):
                payload = _build_payload(raw_args, used_tool_call=True)
                if payload:
                    return payload

    # Fallback: handle 3B models emitting tool-call JSON or SQL in plain text
    content = getattr(message, "content", None)
    if content is None and isinstance(message, dict):
        content = message.get("content")
    text = str(content or "").strip()
    if not text:
        return None

    fence_match = _SQL_FENCE_RE.search(text)
    fence_lang = (fence_match.group(1) or "").lower() if fence_match else ""
    fence_body = fence_match.group(2).strip() if fence_match else None

    for parsed in _parse_json_candidates(text, fence_body):
        payload = _extract_from_dict(parsed, used_tool_call=False)
        if payload:
            return payload

    if fence_body and fence_lang != "json" and not fence_body.startswith("{"):
        return ToolPayload(
            sql=fence_body,
            explanation="",
            chart_type="table",
            x_axis=None,
            y_axis=None,
            used_tool_call=False,
        )

    return None