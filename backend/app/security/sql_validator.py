from dataclasses import dataclass
from typing import Any, FrozenSet, List, Optional, Set, Union
import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from app.config import get_settings


class SQLSecurityError(Exception):
    """Raised when generated SQL violates deterministic security guardrails."""


class SQLSyntaxError(SQLSecurityError):
    """SQL could not be parsed. Not an attack, so the model may retry."""


class RestrictedTableError(SQLSecurityError):
    """Raised when SQL references an admin-restricted table (hard block, 0 retries)."""

    def __init__(self, table_name: str) -> None:
        self.table_name = table_name
        super().__init__(f"Access to table '{table_name}' is not in the allowlist.")


class UnknownTableError(SQLSecurityError):
    """Raised when SQL references an unallowlisted table (bounded retry candidate)."""

    def __init__(self, table_name: str) -> None:
        self.table_name = table_name
        super().__init__(f"Access to table '{table_name}' is not in the allowlist.")


@dataclass(frozen=True)
class ValidationResult:
    safe_sql: str
    referenced_tables: FrozenSet[str]
    limit_enforced: bool


_FORBIDDEN_NODE_NAMES = (
    "Insert",
    "Update",
    "Delete",
    "Drop",
    "Alter",
    "Create",
    "TruncateTable",
    "Truncate",
    "Grant",
    "Revoke",
    "Merge",
    "Command",      # Catches COPY, DO, EXECUTE, CALL, VACUUM, etc.
    "Copy",
    "Transaction",
    "Commit",
    "Rollback",
    "Into",         # Blocks SELECT ... INTO new_table
    "Lock",
    "LoadData",
    "Set",
    "Pragma",
    "Use",
)

FORBIDDEN_EXPRESSIONS = tuple(
    getattr(exp, name) for name in _FORBIDDEN_NODE_NAMES if hasattr(exp, name)
)

# Dangerous PostgreSQL functions (DoS, file reads, SSRF/dblink, config tampering)
FORBIDDEN_FUNCTIONS: FrozenSet[str] = frozenset(
    {
        "pg_sleep",
        "pg_read_file",
        "pg_read_binary_file",
        "pg_ls_dir",
        "pg_stat_file",
        "pg_terminate_backend",
        "pg_cancel_backend",
        "pg_advisory_lock",
        "pg_reload_conf",
        "lo_import",
        "lo_export",
        "dblink",
        "dblink_exec",
        "dblink_connect",
        "query_to_xml",
        "table_to_xml",
        "schema_to_xml",
        "database_to_xml",
        "set_config",
        "current_setting",
    }
)


# Functions sqlglot doesn't model arrive as "Anonymous". Some of them run a SQL
# string or read any table, so only these known-harmless ones are accepted.
SAFE_UNMODELLED_FUNCTIONS: FrozenSet[str] = frozenset(
    {
        "age", "array_length", "btrim", "cardinality", "char_length", "date_part",
        "format", "initcap", "isfinite", "justify_days", "justify_interval",
        "make_date", "make_interval", "octet_length", "regexp_match", "string_to_array",
        "to_number", "to_timestamp", "width_bucket",
    }
)


def _fold(identifier: Any) -> str:
    """Fold a name the way PostgreSQL does: lowercase unless double-quoted."""
    if not isinstance(identifier, exp.Identifier):
        return ""
    return identifier.this if identifier.quoted else identifier.this.lower()


def _is_cte_reference(table: exp.Table) -> bool:
    """True only if a CTE of this name is in scope at this exact point."""
    name = _fold(table.this)
    child: Any = table
    node: Any = table.parent
    while node is not None:
        visible: List[Any] = []
        if isinstance(node, exp.With):
            # Inside a CTE body: only earlier CTEs (and itself, if RECURSIVE).
            index = next(i for i, c in enumerate(node.expressions) if c is child)
            end = index + 1 if node.args.get("recursive") else index
            visible = node.expressions[:end]
        else:
            clause = node.args.get("with_") or node.args.get("with")
            if clause is not None and clause is not child:
                visible = clause.expressions
        if any(_fold(cte.args["alias"].this) == name for cte in visible):
            return True
        child, node = node, node.parent
    return False


def _extract_func_name(node: exp.Func) -> str:
    if isinstance(node, exp.Anonymous):
        return node.name.lower()
    sql_names = getattr(node, "_sql_names", None)
    if sql_names:
        return sql_names[0].lower()
    return (node.name or node.key or "").lower()


class SQLValidator:
    def __init__(
        self,
        allowed_tables: Optional[Union[FrozenSet[str], Set[str]]] = None,
        allowed_schemas: Optional[Union[FrozenSet[str], Set[str]]] = None,
        restricted_tables: Optional[Union[FrozenSet[str], Set[str]]] = None,
        max_rows: Optional[int] = None,
        max_sql_length: Optional[int] = None,
    ) -> None:
        settings = get_settings()
        tables = settings.allowed_tables if allowed_tables is None else allowed_tables
        schemas = settings.allowed_schemas if allowed_schemas is None else allowed_schemas
        restricted = (
            settings.restricted_tables
            if restricted_tables is None
            else restricted_tables
        )
        self.restricted_tables = frozenset(t.lower() for t in restricted)
        self.allowed_tables = (
            frozenset(t.lower() for t in tables) - self.restricted_tables
        )
        self.allowed_schemas = frozenset(s.lower() for s in schemas)
        self.max_rows = settings.max_rows if max_rows is None else max_rows
        self.max_sql_length = (
            settings.max_sql_length if max_sql_length is None else max_sql_length
        )

    def validate_and_sanitize(self, raw_sql: str) -> ValidationResult:
        if not raw_sql or not raw_sql.strip():
            raise SQLSecurityError("Empty SQL query.")
        if "\x00" in raw_sql:
            raise SQLSecurityError("Null byte detected in SQL query.")
        if len(raw_sql) > self.max_sql_length:
            raise SQLSecurityError(
                f"SQL exceeds maximum length of {self.max_sql_length} characters."
            )

        try:
            statements = [
                stmt
                for stmt in sqlglot.parse(raw_sql, read="postgres")
                if stmt is not None
            ]
        except ParseError as exc:
            raise SQLSyntaxError(f"SQL syntax parse error: {exc}") from exc

        # 1. Block stacked / multi-statement queries and comment-only inputs
        if len(statements) != 1:
            raise SQLSecurityError(
                f"Expected exactly 1 SQL statement, received {len(statements)}."
            )

        ast = statements[0]

        # 2. Enforce SELECT or set operations (UNION / INTERSECT / EXCEPT) at root
        if not isinstance(ast, (exp.Select, exp.SetOperation)):
            raise SQLSecurityError(
                f"Only read-only SELECT queries are permitted (got {type(ast).__name__})."
            )

        # 3. Walk entire AST to block nested writes, DDL, locks, and risky functions
        for node in ast.walk():
            if isinstance(node, FORBIDDEN_EXPRESSIONS):
                raise SQLSecurityError(
                    f"Forbidden SQL operation detected: {type(node).__name__}"
                )

            if isinstance(node, exp.Select) and node.args.get("locks"):
                raise SQLSecurityError(
                    "Row-level locking (FOR UPDATE/SHARE) is forbidden."
                )

            if isinstance(node, exp.Func):
                func_name = _extract_func_name(node)
                if func_name in FORBIDDEN_FUNCTIONS or func_name.startswith("pg_"):
                    raise SQLSecurityError(f"Forbidden function call: {func_name}")
                if (
                    isinstance(node, exp.Anonymous)
                    and func_name not in SAFE_UNMODELLED_FUNCTIONS
                ):
                    raise SQLSecurityError(f"Function is not allowed: {func_name}")

        # 5. Enforce catalog, schema, restricted denylist, and table allowlist
        # Check every table against restricted_tables first so a mixed query never retries
        referenced_tables: Set[str] = set()
        unknown_tables: List[str] = []

        for table in ast.find_all(exp.Table):
            catalog_name = (table.catalog or "").lower()
            schema_name = (table.db or "").lower()
            table_name = _fold(table.this) if table.name else ""

            if catalog_name:
                raise SQLSecurityError(
                    f"Cross-database reference '{catalog_name}' is not permitted."
                )

            if schema_name not in self.allowed_schemas:
                raise SQLSecurityError(
                    f"Access to schema '{schema_name}' is not permitted."
                )

            # Allow safe table-valued functions (risky functions blocked in Step 3)
            if not table_name and isinstance(table.this, exp.Func):
                continue

            if not schema_name and _is_cte_reference(table):
                continue

            if not table_name:
                raise SQLSecurityError("Invalid or empty table reference.")

            if table_name.lower() in self.restricted_tables:
                raise RestrictedTableError(table_name)

            if table_name not in self.allowed_tables:
                unknown_tables.append(table_name)
                continue

            referenced_tables.add(table_name)

        if unknown_tables:
            raise UnknownTableError(unknown_tables[0])

        # 6. Enforce result size cap (inject or clamp LIMIT)
        limit_enforced = False
        existing_limit = ast.args.get("limit")
        if isinstance(existing_limit, exp.Limit):
            limit_expr = existing_limit.expression
            if not (
                isinstance(limit_expr, exp.Literal)
                and limit_expr.is_int
                and 0 <= int(limit_expr.this) <= self.max_rows
            ):
                ast = ast.limit(self.max_rows)
                limit_enforced = True
        else:
            ast = ast.limit(self.max_rows)
            limit_enforced = True

        safe_sql = ast.sql(dialect="postgres")
        return ValidationResult(
            safe_sql=safe_sql,
            referenced_tables=frozenset(referenced_tables),
            limit_enforced=limit_enforced,
        )