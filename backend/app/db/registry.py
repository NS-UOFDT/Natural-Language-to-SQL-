from __future__ import annotations

import ipaddress
import logging
import os
import re
import socket
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, Iterator, List, Mapping, Optional, Tuple, cast
from typing_extensions import LiteralString
from urllib.parse import parse_qsl, urlparse

import psycopg
from cryptography.fernet import Fernet, InvalidToken
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.config import BACKEND_DIR, get_settings
from app.db.session import get_audit_connection

logger = logging.getLogger("bi_copilot.registry")

SAMPLE_SOURCE_ID = "src_sample_demo"

_BLOCKED_SCHEMAS = frozenset({"pg_catalog", "information_schema", "pg_toast"})

_registry_initialized = False


@dataclass(frozen=True)
class DataSourceRecord:
    source_id: str
    display_name: str
    source_type: str  # 'postgres' | 'sample'
    schema_name: str
    allowed_tables: FrozenSet[str]
    restricted_tables: FrozenSet[str]
    connection_url: str
    created_at: Optional[str]

    def to_public_dict(self) -> Dict[str, Any]:
        """Serialize source metadata without exposing credentials."""
        return {
            "source_id": self.source_id,
            "display_name": self.display_name,
            "source_type": self.source_type,
            "schema_name": self.schema_name,
            "allowed_tables": sorted(self.allowed_tables),
            "created_at": self.created_at,
        }


def _get_fernet() -> Fernet:
    settings = get_settings()
    raw_key = settings.encryption_key.strip()
    if raw_key:
        try:
            return Fernet(raw_key.encode("utf-8"))
        except Exception as exc:
            raise ValueError(
                "Invalid ENCRYPTION_KEY in backend/.env. Generate one with Fernet.generate_key()."
            ) from exc

    # Local dev fallback persisted outside source control (add .fernet_key to .gitignore)
    key_path = BACKEND_DIR / ".fernet_key"
    if key_path.exists():
        return Fernet(key_path.read_bytes().strip())

    generated = Fernet.generate_key()
    key_path.write_bytes(generated)
    try:
        os.chmod(key_path, 0o600)
    except OSError:
        pass
    logger.warning(
        "ENCRYPTION_KEY not set in backend/.env; generated local key at %s.",
        key_path,
    )
    return Fernet(generated)


def encrypt_secret(plaintext: str) -> str:
    return _get_fernet().encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(token: str) -> str:
    try:
        return _get_fernet().decrypt(token.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError(
            "Unable to decrypt saved database URL. Verify ENCRYPTION_KEY matches the key used when saving."
        ) from exc


def validate_postgres_url(raw_url: str) -> str:
    url = raw_url.strip()
    if not url or "\x00" in url or any(c.isspace() for c in url):
        raise ValueError("Enter a valid PostgreSQL connection URL without spaces.")
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]

    parsed = urlparse(url)
    if parsed.scheme != "postgresql":
        raise ValueError("Connection URL must start with postgresql:// or postgres://.")

    # libpq lets ?host= / ?hostaddr= override the host checked below.
    safe_params = {"sslmode", "channel_binding", "connect_timeout", "application_name"}
    extra = {k for k, _ in parse_qsl(parsed.query, keep_blank_values=True)} - safe_params
    if extra:
        raise ValueError(f"Unsupported connection URL option(s): {', '.join(sorted(extra))}.")

    hostname = parsed.hostname
    if not hostname:
        raise ValueError("Connection URL is missing a database host.")

    db_name = (parsed.path or "").lstrip("/")
    if not db_name:
        raise ValueError("Connection URL is missing a database name.")

    settings = get_settings()
    if not settings.allow_private_db_hosts:
        port = parsed.port or 5432
        try:
            addr_infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise ValueError(f"Could not resolve database host '{hostname}'.") from exc

        for info in addr_infos:
            ip_str = info[4][0]
            ip_obj = ipaddress.ip_address(ip_str)
            if (
                ip_obj.is_private
                or ip_obj.is_loopback
                or ip_obj.is_link_local
                or ip_obj.is_reserved
                or ip_obj.is_multicast
                or ip_obj.is_unspecified
            ):
                raise ValueError(
                    f"Host '{hostname}' resolves to a restricted/internal address ({ip_str}). "
                    "Set ALLOW_PRIVATE_DB_HOSTS=true in backend/.env only for local dev testing."
                )

    return url


def _validate_schema_name(schema_name: str) -> str:
    cleaned = schema_name.strip().lower() or "public"
    if cleaned in _BLOCKED_SCHEMAS or not re.match(r"^[a-z_][a-z0-9_]{0,62}$", cleaned):
        raise ValueError(f"Invalid or restricted schema name: '{schema_name}'.")
    return cleaned


def ensure_registry_schema(force: bool = False) -> None:
    """Create data_sources registry table if missing."""
    global _registry_initialized
    if _registry_initialized and not force:
        return

    with get_audit_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS data_sources (
                    source_id VARCHAR(64) PRIMARY KEY,
                    display_name VARCHAR(120) NOT NULL,
                    source_type VARCHAR(20) NOT NULL,
                    schema_name VARCHAR(63) NOT NULL DEFAULT 'public',
                    connection_url_encrypted TEXT,
                    allowed_tables JSONB NOT NULL,
                    restricted_tables JSONB NOT NULL DEFAULT '[]'::jsonb,
                    created_at TIMESTAMPTZ DEFAULT NOW()
                );
                """
            )
    _registry_initialized = True


@contextmanager
def get_readonly_connection_for_url(
    db_url: str,
    schema_name: str = "public",
    statement_timeout_ms: Optional[int] = None,
) -> Iterator[psycopg.Connection]:
    settings = get_settings()
    timeout = int(
        settings.statement_timeout_ms
        if statement_timeout_ms is None
        else statement_timeout_ms
    )
    safe_schema = _validate_schema_name(schema_name)

    conn = psycopg.connect(
        db_url, row_factory=cast(Any, dict_row), connect_timeout=5
    )
    try:
        conn.read_only = True
        with conn.transaction():
            conn.execute(
                sql.SQL("SET LOCAL statement_timeout = {}").format(
                    sql.Literal(timeout)
                )
            )
            conn.execute("SET LOCAL lock_timeout = 2000")
            conn.execute(
                sql.SQL("SET LOCAL search_path TO {}").format(
                    sql.Identifier(safe_schema)
                )
            )
            yield conn
    finally:
        conn.close()


def execute_source_query(
    source: DataSourceRecord,
    safe_sql: str,
) -> Tuple[List[str], List[Dict[str, Any]]]:
    """Run an AST-validated SELECT query strictly scoped to the source's schema."""
    with get_readonly_connection_for_url(
        source.connection_url, schema_name=source.schema_name
    ) as conn:
        with conn.cursor() as cur:
            cur.execute(sql.SQL(cast(LiteralString, safe_sql)))
            columns = [desc.name for desc in cur.description] if cur.description else []
            rows = [dict(cast(Mapping[str, Any], r)) for r in cur.fetchall()]
            return columns, rows


def _row_to_record(row: Mapping[str, Any]) -> DataSourceRecord:
    settings = get_settings()
    source_type = str(row["source_type"])
    encrypted = row.get("connection_url_encrypted")

    if source_type == "sample" or not encrypted:
        conn_url = settings.readonly_database_url
    else:
        conn_url = decrypt_secret(str(encrypted))

    allowed_raw = row.get("allowed_tables") or []
    restricted_raw = row.get("restricted_tables") or []
    restricted = (
        frozenset(str(t).lower() for t in restricted_raw) | settings.restricted_tables
    )
    allowed = frozenset(str(t).lower() for t in allowed_raw) - restricted
    created_at = row.get("created_at")

    return DataSourceRecord(
        source_id=str(row["source_id"]),
        display_name=str(row["display_name"]),
        source_type=source_type,
        schema_name=str(row.get("schema_name") or "public").lower(),
        allowed_tables=allowed,
        restricted_tables=restricted,
        connection_url=conn_url,
        created_at=created_at.isoformat() if created_at is not None else None,
    )


def list_sources() -> List[Dict[str, Any]]:
    ensure_registry_schema()
    with get_audit_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT source_id, display_name, source_type, schema_name,
                       allowed_tables, restricted_tables, created_at
                FROM data_sources
                ORDER BY created_at DESC, source_id ASC;
                """
            )
            results: List[Dict[str, Any]] = []
            for raw in cur.fetchall():
                row = cast(Mapping[str, Any], raw)
                results.append(
                    {
                        "source_id": str(row["source_id"]),
                        "display_name": str(row["display_name"]),
                        "source_type": str(row["source_type"]),
                        "schema_name": str(row["schema_name"]),
                        "allowed_tables": sorted(
                            str(t).lower() for t in (row.get("allowed_tables") or [])
                        ),
                        "created_at": (
                            row["created_at"].isoformat()
                            if row.get("created_at") is not None
                            else None
                        ),
                    }
                )
            return results


def get_source(source_id: str) -> Optional[DataSourceRecord]:
    ensure_registry_schema()
    with get_audit_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT source_id, display_name, source_type, schema_name,
                       connection_url_encrypted, allowed_tables,
                       restricted_tables, created_at
                FROM data_sources
                WHERE source_id = %s;
                """,
                (source_id,),
            )
            raw = cur.fetchone()
            if not raw:
                return None
            return _row_to_record(cast(Mapping[str, Any], raw))


def _list_schema_objects(db_url: str, schema_name: str) -> List[Dict[str, str]]:
    with get_readonly_connection_for_url(db_url, schema_name=schema_name) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT table_name, table_type
                FROM information_schema.tables
                WHERE table_schema = %s
                  AND table_type IN ('BASE TABLE', 'VIEW')
                ORDER BY table_name;
                """,
                (schema_name,),
            )
            items: List[Dict[str, str]] = []
            for raw in cur.fetchall():
                row = cast(Mapping[str, Any], raw)
                items.append(
                    {
                        "table_name": str(row["table_name"]).lower(),
                        "table_type": str(row["table_type"]),
                    }
                )
            return items


def inspect_postgres_tables(
    connection_url: str,
    schema_name: str = "public",
) -> List[Dict[str, str]]:
    settings = get_settings()
    safe_url = validate_postgres_url(connection_url)
    safe_schema = _validate_schema_name(schema_name)
    all_tables = _list_schema_objects(safe_url, safe_schema)
    return [
        item
        for item in all_tables
        if item["table_name"] not in settings.restricted_tables
    ]


def create_postgres_source(
    display_name: str,
    connection_url: str,
    selected_tables: List[str],
    schema_name: str = "public",
) -> DataSourceRecord:
    ensure_registry_schema()
    settings = get_settings()
    clean_name = display_name.strip()
    if len(clean_name) < 2 or len(clean_name) > 120:
        raise ValueError("Display name must be between 2 and 120 characters.")

    safe_url = validate_postgres_url(connection_url)
    safe_schema = _validate_schema_name(schema_name)

    all_discovered = {
        item["table_name"] for item in _list_schema_objects(safe_url, safe_schema)
    }
    selectable = all_discovered - settings.restricted_tables

    requested = {t.strip().lower() for t in selected_tables if t.strip()}
    if not requested:
        raise ValueError("Select at least one table to share.")

    invalid = requested - selectable
    if invalid:
        raise ValueError(
            f"Requested table(s) are unavailable or restricted: {', '.join(sorted(invalid))}."
        )

    # Any unchecked existing table is explicitly marked restricted (0-retry hard block)
    unchecked_tables = all_discovered - requested
    restricted = sorted(settings.restricted_tables | unchecked_tables)
    allowed = sorted(requested)

    source_id = f"src_{uuid.uuid4().hex[:12]}"
    encrypted = encrypt_secret(safe_url)

    with get_audit_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO data_sources (
                    source_id, display_name, source_type, schema_name,
                    connection_url_encrypted, allowed_tables, restricted_tables
                )
                VALUES (%s, %s, 'postgres', %s, %s, %s, %s)
                RETURNING source_id, display_name, source_type, schema_name,
                          connection_url_encrypted, allowed_tables,
                          restricted_tables, created_at;
                """,
                (
                    source_id,
                    clean_name,
                    safe_schema,
                    encrypted,
                    Jsonb(allowed),
                    Jsonb(restricted),
                ),
            )
            row = cast(Mapping[str, Any], cur.fetchone())
            return _row_to_record(row)


def create_sample_source() -> DataSourceRecord:
    ensure_registry_schema()
    existing = get_source(SAMPLE_SOURCE_ID)
    if existing is not None:
        return existing

    settings = get_settings()
    available = {
        item["table_name"]
        for item in _list_schema_objects(settings.readonly_database_url, "public")
    }
    allowed = sorted(settings.sample_tables & available)
    if not allowed:
        raise ValueError(
            "Sample demo tables were not found in analytics_db. Run db/init.sql and db/seed.py first."
        )

    unchecked = available - set(allowed)
    restricted = sorted(settings.restricted_tables | unchecked)

    with get_audit_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO data_sources (
                    source_id, display_name, source_type, schema_name,
                    connection_url_encrypted, allowed_tables, restricted_tables
                )
                VALUES (%s, %s, 'sample', 'public', NULL, %s, %s)
                ON CONFLICT (source_id) DO UPDATE
                    SET allowed_tables = EXCLUDED.allowed_tables
                RETURNING source_id, display_name, source_type, schema_name,
                          connection_url_encrypted, allowed_tables,
                          restricted_tables, created_at;
                """,
                (
                    SAMPLE_SOURCE_ID,
                    "Sample Sales Demo",
                    Jsonb(allowed),
                    Jsonb(restricted),
                ),
            )
            row = cast(Mapping[str, Any], cur.fetchone())
            return _row_to_record(row)


def delete_source(source_id: str) -> bool:
    ensure_registry_schema()
    existing = get_source(source_id)
    if existing is None:
        return False

    with get_audit_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM data_sources WHERE source_id = %s;", (source_id,))
    return True