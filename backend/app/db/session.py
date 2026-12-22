from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Tuple, cast

from typing_extensions import LiteralString

import psycopg
from psycopg.rows import dict_row
from psycopg.sql import SQL, Literal

from app.config import get_settings


@contextmanager
def get_readonly_connection() -> Iterator[psycopg.Connection]:
    settings = get_settings()
    conn = psycopg.connect(settings.readonly_database_url, row_factory=cast(Any, dict_row))
    try:
        conn.read_only = True
        with conn.transaction():
            timeout_ms = int(settings.statement_timeout_ms)
            conn.execute(
                SQL("SET LOCAL statement_timeout = {}").format(Literal(timeout_ms))
            )
            yield conn
    finally:
        conn.close()


@contextmanager
def get_audit_connection() -> Iterator[psycopg.Connection]:
    settings = get_settings()
    with psycopg.connect(
        settings.audit_database_url, row_factory=cast(Any, dict_row)
    ) as conn:
        yield conn


def execute_readonly_query(safe_sql: str) -> Tuple[List[str], List[Dict[str, Any]]]:
    """Run an already AST-validated SELECT query using the read-only DB role."""
    with get_readonly_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(SQL(cast(LiteralString, safe_sql)))
            columns = [desc.name for desc in cur.description] if cur.description else []
            rows = cur.fetchall()
            return columns, cast(List[Dict[str, Any]], list(rows))