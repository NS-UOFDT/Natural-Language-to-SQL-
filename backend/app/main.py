from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from functools import lru_cache
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from ollama import Client
from pydantic import BaseModel, ConfigDict, Field

from app.agent.copilot import SQLCopilot
from app.config import get_settings
from app.db.registry import (
    create_postgres_source,
    create_sample_source,
    delete_source,
    ensure_registry_schema,
    get_source,
    inspect_postgres_tables,
    list_sources,
)
from app.db.session import get_audit_connection, get_readonly_connection
from app.telemetry.logger import get_recent_logs

logger = logging.getLogger("bi_copilot.api")
settings = get_settings()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        ensure_registry_schema()
    except Exception as exc:
        logger.warning("Registry bootstrap deferred until DB is ready: %s", exc)
    yield


app = FastAPI(title=settings.app_name, version="0.2.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class InspectPostgresRequest(BaseModel):
    connection_url: str = Field(..., min_length=10, max_length=1000)
    schema_name: str = Field(default="public", max_length=63)


class CreatePostgresSourceRequest(BaseModel):
    display_name: str = Field(..., min_length=2, max_length=120)
    connection_url: str = Field(..., min_length=10, max_length=1000)
    schema_name: str = Field(default="public", max_length=63)
    allowed_tables: List[str] = Field(..., min_length=1)


class QueryRequest(BaseModel):
    # Explicitly forbid extra fields (e.g., client attempting to pass allowed_tables)
    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(..., min_length=2, max_length=64)
    prompt: str = Field(..., min_length=2, max_length=1000)


class ChartConfig(BaseModel):
    type: str
    x_axis: Optional[str] = None
    y_axis: Optional[str] = None


class QueryResponse(BaseModel):
    status: str
    source_id: str
    source_name: str
    log_id: Optional[int] = None
    prompt: str
    sql: Optional[str] = None
    explanation: str
    referenced_tables: List[str]
    columns: List[str]
    rows: List[Dict[str, Any]]
    row_count: int
    chart: ChartConfig
    retry_count: int
    latency_ms: int
    error: Optional[str] = None
    attempts: List[Dict[str, Any]]


@lru_cache
def get_copilot() -> SQLCopilot:
    return SQLCopilot()


def generate_starter_prompts(schema: Dict[str, Any]) -> List[Dict[str, str]]:
    prompts: List[Dict[str, str]] = [
        {"label": "What tables do we have?", "prompt": "What tables do we have?"}
    ]
    for name in list(schema.get("tables", {}))[:3]:
        prompts.append(
            {"label": f"Count {name}", "prompt": f"How many rows are in {name}?"}
        )
    return prompts


def _source_bundle(source_record) -> Dict[str, Any]:
    copilot = get_copilot()
    schema = copilot.get_schema(source_record, refresh=True)
    return {
        "source": source_record.to_public_dict(),
        "tables": schema["tables"],
        "starter_prompts": generate_starter_prompts(schema),
    }


@app.get("/api/health")
def health() -> Dict[str, Any]:
    checks: Dict[str, Any] = {
        "readonly_db": False,
        "audit_db": False,
        "ollama": False,
        "model_available": False,
        "model": settings.ollama_model,
    }

    try:
        with get_readonly_connection() as conn:
            conn.execute("SELECT 1;")
        checks["readonly_db"] = True
    except Exception as exc:
        checks["readonly_db_error"] = str(exc).splitlines()[0]

    try:
        with get_audit_connection() as conn:
            conn.execute("SELECT 1;")
        checks["audit_db"] = True
    except Exception as exc:
        checks["audit_db_error"] = str(exc).splitlines()[0]

    try:
        client = Client(host=settings.ollama_host, timeout=5)
        listed = client.list()
        models = getattr(listed, "models", None) or (
            listed.get("models", []) if isinstance(listed, dict) else []
        )
        names = [
            getattr(m, "model", None)
            or (m.get("model") or m.get("name") if isinstance(m, dict) else "")
            for m in models
        ]
        checks["ollama"] = True
        checks["model_available"] = any(
            isinstance(n, str)
            and (n == settings.ollama_model or n.startswith(f"{settings.ollama_model}:"))
            for n in names
        )
    except Exception as exc:
        checks["ollama_error"] = str(exc)

    healthy = checks["audit_db"] and checks["ollama"] and checks["model_available"]
    return {"status": "ok" if healthy else "degraded", "checks": checks}


@app.get("/api/sources")
def get_sources() -> Dict[str, Any]:
    try:
        return {"sources": list_sources()}
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Failed to list sources: {exc}")


@app.post("/api/sources/postgres/inspect")
def inspect_postgres(request: InspectPostgresRequest) -> Dict[str, Any]:
    try:
        tables = inspect_postgres_tables(
            connection_url=request.connection_url,
            schema_name=request.schema_name,
        )
        return {
            "schema_name": request.schema_name.strip().lower() or "public",
            "tables": tables,
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        msg = str(exc).strip().splitlines()[0]
        raise HTTPException(
            status_code=400,
            detail=f"Could not connect or inspect PostgreSQL database: {msg}",
        )


@app.post("/api/sources/postgres")
def add_postgres_source(request: CreatePostgresSourceRequest) -> Dict[str, Any]:
    try:
        record = create_postgres_source(
            display_name=request.display_name,
            connection_url=request.connection_url,
            selected_tables=request.allowed_tables,
            schema_name=request.schema_name,
        )
        return _source_bundle(record)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        msg = str(exc).strip().splitlines()[0]
        raise HTTPException(status_code=400, detail=f"Failed to register source: {msg}")


@app.post("/api/sources/sample")
def add_sample_source() -> Dict[str, Any]:
    try:
        record = create_sample_source()
        return _source_bundle(record)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        msg = str(exc).strip().splitlines()[0]
        raise HTTPException(status_code=400, detail=f"Failed to load sample demo: {msg}")


@app.delete("/api/sources/{source_id}")
def remove_source(source_id: str) -> Dict[str, Any]:
    deleted = delete_source(source_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Data source not found.")
    get_copilot().clear_source_cache(source_id)
    return {"deleted": True, "source_id": source_id}


@app.get("/api/sources/{source_id}/schema")
def source_schema(
    source_id: str,
    refresh: bool = Query(default=False),
) -> Dict[str, Any]:
    record = get_source(source_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Data source not found.")
    try:
        schema = get_copilot().get_schema(record, refresh=refresh)
        return {
            "source": record.to_public_dict(),
            "tables": schema["tables"],
            "starter_prompts": generate_starter_prompts(schema),
        }
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Schema introspection failed: {exc}",
        )


@app.get("/api/logs")
def logs(limit: int = Query(default=20, ge=1, le=100)) -> Dict[str, Any]:
    try:
        return {"logs": get_recent_logs(limit=limit)}
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Failed to read audit logs: {exc}")


@app.post("/api/query", response_model=QueryResponse)
def run_query(request: QueryRequest) -> Dict[str, Any]:
    record = get_source(request.source_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Data source not found.")
    return get_copilot().run(record, request.prompt.strip())