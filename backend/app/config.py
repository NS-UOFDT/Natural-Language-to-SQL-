from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import FrozenSet

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[1]

_MANDATORY_RESTRICTED = frozenset({"data_sources", "query_audit_logs"})


def _parse_identifier_set(raw: str) -> FrozenSet[str]:
    """Parse a comma-separated list (or JSON array) into lowercase identifiers."""
    text = raw.strip()
    if not text:
        return frozenset()
    if text.startswith("["):
        try:
            items = json.loads(text)
            if isinstance(items, list):
                return frozenset(
                    str(item).strip().lower() for item in items if str(item).strip()
                )
        except json.JSONDecodeError:
            pass
    return frozenset(
        item.strip().strip("\"'").lower()
        for item in text.split(",")
        if item.strip().strip("\"'")
    )


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "NL2SQL BI Copilot"

    # Internal app database connections (keep real credentials in backend/.env)
    readonly_database_url: str = (
        "postgresql://bi_readonly:readonly_dev_password@localhost:5432/analytics_db"
    )
    audit_database_url: str = (
        "postgresql://postgres:CHANGE_ME@localhost:5432/analytics_db"
    )

    # Security settings for user-connected databases
    encryption_key: str = ""
    allow_private_db_hosts: bool = False

    # Local Ollama inference (sized for 8GB RAM laptops)
    ollama_host: str = "http://localhost:11434"
    ollama_model: str = "llama3.2:3b"
    ollama_timeout_seconds: int = 180

    # Agent & guardrail limits
    max_retries: int = 2
    max_rows: int = 500
    max_sql_length: int = 4000
    statement_timeout_ms: int = 5000

    # Opt-in sample dataset tables & baseline denylist
    sample_tables_config: str = Field(
        default="customers,products,orders,order_items",
        validation_alias="SAMPLE_TABLES",
    )
    restricted_tables_config: str = Field(
        default="internal_audit_secrets,query_audit_logs,data_sources",
        validation_alias="RESTRICTED_TABLES",
    )

    @property
    def restricted_tables(self) -> FrozenSet[str]:
        return _parse_identifier_set(self.restricted_tables_config) | _MANDATORY_RESTRICTED

    @property
    def sample_tables(self) -> FrozenSet[str]:
        return _parse_identifier_set(self.sample_tables_config) - self.restricted_tables

    # Kept for backwards compatibility with SQLValidator defaults & red-team unit tests
    @property
    def allowed_tables(self) -> FrozenSet[str]:
        return self.sample_tables

    @property
    def allowed_schemas(self) -> FrozenSet[str]:
        return frozenset({"", "public"})


@lru_cache
def get_settings() -> Settings:
    return Settings()