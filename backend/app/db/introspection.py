from __future__ import annotations

from typing import Any, Dict, List, Mapping, cast

from psycopg import sql

from app.db.registry import DataSourceRecord, get_readonly_connection_for_url

# Optional low-cardinality columns safe to inspect for exact filter values
CATEGORICAL_COLUMNS = {
    ("customers", "segment"),
    ("customers", "region"),
    ("products", "category"),
    ("orders", "status"),
}

_COMPACT_TYPES = {
    "character varying": "varchar",
    "double precision": "double",
    "timestamp with time zone": "timestamptz",
    "timestamp without time zone": "timestamp",
    "integer": "int",
}


def _compact_pg_type(data_type: str) -> str:
    lowered = data_type.lower()
    return _COMPACT_TYPES.get(lowered, lowered)


def get_schema_metadata(source: DataSourceRecord) -> Dict[str, Any]:
    """Read columns, foreign keys, and sample filter values for this source's ticked tables."""
    allowed = sorted(source.allowed_tables)
    if not allowed:
        return {"tables": {}}

    schemas = [source.schema_name]

    tables: Dict[str, Dict[str, Any]] = {
        name: {"columns": [], "foreign_keys": [], "sample_values": {}}
        for name in allowed
    }
    table_schemas: Dict[str, str] = {}

    with get_readonly_connection_for_url(
        source.connection_url, schema_name=source.schema_name
    ) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT table_schema, table_name, column_name, data_type, is_nullable
                FROM information_schema.columns
                WHERE table_schema = ANY(%s)
                  AND table_name = ANY(%s)
                ORDER BY table_schema, table_name, ordinal_position;
                """,
                (schemas, allowed),
            )
            for raw_row in cur.fetchall():
                row = cast(Mapping[str, Any], raw_row)
                tbl_name = str(row["table_name"])
                table_schemas.setdefault(tbl_name, str(row["table_schema"]))
                tables[tbl_name]["columns"].append(
                    {
                        "name": row["column_name"],
                        "type": row["data_type"],
                        "nullable": row["is_nullable"] == "YES",
                    }
                )

            # pg_constraint, not information_schema: the latter hides foreign keys
            # from roles that do not own the tables (e.g. bi_readonly).
            cur.execute(
                """
                SELECT t.relname AS table_name, a.attname AS column_name,
                       rt.relname AS ref_table, ra.attname AS ref_column
                FROM pg_catalog.pg_constraint c
                JOIN pg_catalog.pg_class t ON t.oid = c.conrelid
                JOIN pg_catalog.pg_namespace n ON n.oid = t.relnamespace
                JOIN pg_catalog.pg_class rt ON rt.oid = c.confrelid
                CROSS JOIN LATERAL unnest(c.conkey, c.confkey) AS k(col, refcol)
                JOIN pg_catalog.pg_attribute a
                    ON a.attrelid = t.oid AND a.attnum = k.col
                JOIN pg_catalog.pg_attribute ra
                    ON ra.attrelid = rt.oid AND ra.attnum = k.refcol
                WHERE c.contype = 'f'
                  AND n.nspname = ANY(%s)
                  AND t.relname = ANY(%s)
                  AND rt.relname = ANY(%s)
                  AND rt.relnamespace = t.relnamespace
                ORDER BY t.relname, a.attname;
                """,
                (schemas, allowed, allowed),
            )
            for raw_row in cur.fetchall():
                row = cast(Mapping[str, Any], raw_row)
                tables[str(row["table_name"])]["foreign_keys"].append(
                    {
                        "column": row["column_name"],
                        "references": f"{row['ref_table']}.{row['ref_column']}",
                    }
                )

            # Sample values are only read from the bundled demo data.
            categorical = CATEGORICAL_COLUMNS if source.source_type == "sample" else set()
            for table_name, col_name in sorted(categorical):
                if table_name not in tables or table_name not in table_schemas:
                    continue
                existing_cols = {
                    str(c["name"]).lower() for c in tables[table_name]["columns"]
                }
                if col_name.lower() not in existing_cols:
                    continue

                schema_name = table_schemas[table_name]
                query = sql.SQL(
                    "SELECT DISTINCT {} AS val FROM {}.{} "
                    "WHERE {} IS NOT NULL ORDER BY val LIMIT 15;"
                ).format(
                    sql.Identifier(col_name),
                    sql.Identifier(schema_name),
                    sql.Identifier(table_name),
                    sql.Identifier(col_name),
                )
                cur.execute(query)
                values = [
                    str(cast(Mapping[str, Any], r)["val"]) for r in cur.fetchall()
                ]
                tables[table_name]["sample_values"][col_name] = values

    return {"tables": tables}


def format_schema_for_prompt(schema: Dict[str, Any]) -> str:
    """Format allowlisted metadata as compact PostgreSQL DDL for small local models."""
    table_map = schema.get("tables", {})
    if not table_map:
        return "-- No tables are currently allowlisted."

    blocks: List[str] = [
        "-- Allowlisted PostgreSQL Tables (NO other tables or lookup tables exist):"
    ]
    for table_name, meta in table_map.items():
        fk_lookup: Dict[str, str] = {}
        for fk in meta.get("foreign_keys", []):
            ref = str(fk["references"])
            if "." in ref:
                ref_table, ref_col = ref.split(".", 1)
                if ref_table in table_map:
                    fk_lookup[str(fk["column"])] = f" REFERENCES {ref_table}({ref_col})"

        sample_values: Dict[str, List[str]] = meta.get("sample_values", {})
        columns: List[Dict[str, Any]] = meta.get("columns", [])
        if not columns:
            continue

        col_lines: List[str] = []
        for idx, col in enumerate(columns):
            col_name = str(col["name"])
            col_type = _compact_pg_type(str(col["type"]))
            fk_clause = fk_lookup.get(col_name, "")
            comma = "," if idx < len(columns) - 1 else ""
            comment = ""
            if col_name in sample_values and sample_values[col_name]:
                quoted = ", ".join(f"'{v}'" for v in sample_values[col_name])
                comment = f" -- values: {quoted}"
            col_lines.append(f"  {col_name} {col_type}{fk_clause}{comma}{comment}")

        blocks.append(f"CREATE TABLE {table_name} (\n" + "\n".join(col_lines) + "\n);")

    return "\n".join(blocks)