from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, cast

from app.db.session import get_audit_connection

logger = logging.getLogger("bi_copilot.telemetry")


def log_execution(
    user_prompt: str,
    generated_sql: Optional[str],
    status: str,
    error_message: Optional[str],
    retry_count: int,
    latency_ms: int,
) -> Optional[int]:
    """Persist an execution record to query_audit_logs."""
    try:
        with get_audit_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO query_audit_logs (
                        user_prompt,
                        generated_sql,
                        status,
                        error_message,
                        retry_count,
                        latency_ms
                    )
                    VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING log_id;
                    """,
                    (
                        user_prompt,
                        generated_sql,
                        status,
                        error_message[:1000] if error_message else None,
                        retry_count,
                        latency_ms,
                    ),
                )
                row = cur.fetchone()
                return int(cast(Dict[str, Any], row)["log_id"]) if row else None
    except Exception as exc:
        logger.warning("Failed to write audit log: %s", exc)
        return None


def get_recent_logs(limit: int = 20) -> List[Dict[str, Any]]:
    """Fetch recent execution audit records for the BI dashboard."""
    with get_audit_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    log_id,
                    created_at,
                    user_prompt,
                    generated_sql,
                    status,
                    error_message,
                    retry_count,
                    latency_ms
                FROM query_audit_logs
                ORDER BY log_id DESC
                LIMIT %s;
                """,
                (limit,),
            )
            rows = cur.fetchall()

    results: List[Dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        if item.get("created_at") is not None:
            item["created_at"] = item["created_at"].isoformat()
        results.append(item)
    return results