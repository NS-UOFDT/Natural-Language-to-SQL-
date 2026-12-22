const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000"
).replace(/\/+$/, "");

export interface HealthChecks {
  readonly_db: boolean;
  audit_db: boolean;
  ollama: boolean;
  model_available: boolean;
  model: string;
  readonly_db_error?: string;
  audit_db_error?: string;
  ollama_error?: string;
}

export interface HealthResponse {
  status: "ok" | "degraded" | string;
  checks: HealthChecks;
}

export interface DataSource {
  source_id: string;
  display_name: string;
  source_type: "postgres" | "sample" | string;
  schema_name: string;
  allowed_tables: string[];
  created_at: string | null;
}

export interface SourcesResponse {
  sources: DataSource[];
}

export interface DiscoveredTable {
  table_name: string;
  table_type: string;
}

export interface InspectTablesResponse {
  schema_name: string;
  tables: DiscoveredTable[];
}

export interface ColumnMeta {
  name: string;
  type: string;
  nullable: boolean;
}

export interface ForeignKeyMeta {
  column: string;
  references: string;
}

export interface TableSchema {
  columns: ColumnMeta[];
  foreign_keys: ForeignKeyMeta[];
  sample_values: Record<string, string[]>;
}

export interface StarterPrompt {
  label: string;
  prompt: string;
}

export interface SourceSchemaResponse {
  source: DataSource;
  tables: Record<string, TableSchema>;
  starter_prompts: StarterPrompt[];
}

export interface AuditLog {
  log_id: number;
  created_at: string | null;
  user_prompt: string;
  generated_sql: string | null;
  status: "success" | "blocked" | "failed" | string;
  error_message: string | null;
  retry_count: number;
  latency_ms: number | null;
}

export interface LogsResponse {
  logs: AuditLog[];
}

export type ChartKind = "bar" | "line" | "area" | "pie" | "table";

export interface ChartConfig {
  type: ChartKind;
  x_axis: string | null;
  y_axis: string | null;
}

export interface AttemptTrace {
  attempt: number;
  stage: string;
  status: string;
  sql?: string;
  detail?: string;
}

export type QueryCellValue = string | number | boolean | null;

export interface QueryResponse {
  status: "success" | "info" | "blocked" | "failed" | string;
  source_id: string;
  source_name: string;
  log_id: number | null;
  prompt: string;
  sql: string | null;
  explanation: string;
  referenced_tables: string[];
  columns: string[];
  rows: Record<string, QueryCellValue>[];
  row_count: number;
  chart: ChartConfig;
  retry_count: number;
  latency_ms: number;
  error: string | null;
  attempts: AttemptTrace[];
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    cache: "no-store",
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers || {}),
    },
  });

  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    try {
      const errBody = await response.json();
      if (typeof errBody?.detail === "string") {
        message = errBody.detail;
      }
    } catch {
      // Keep status text fallback
    }
    throw new Error(message);
  }

  return (await response.json()) as T;
}

export function fetchHealth(): Promise<HealthResponse> {
  return requestJson<HealthResponse>("/api/health");
}

export function fetchSources(): Promise<SourcesResponse> {
  return requestJson<SourcesResponse>("/api/sources");
}

export function inspectPostgresTables(
  connectionUrl: string,
  schemaName = "public"
): Promise<InspectTablesResponse> {
  return requestJson<InspectTablesResponse>("/api/sources/postgres/inspect", {
    method: "POST",
    body: JSON.stringify({
      connection_url: connectionUrl,
      schema_name: schemaName,
    }),
  });
}

export function createPostgresSource(payload: {
  display_name: string;
  connection_url: string;
  schema_name: string;
  allowed_tables: string[];
}): Promise<SourceSchemaResponse> {
  return requestJson<SourceSchemaResponse>("/api/sources/postgres", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function enableSampleDemo(): Promise<SourceSchemaResponse> {
  return requestJson<SourceSchemaResponse>("/api/sources/sample", {
    method: "POST",
  });
}

export function deleteSource(
  sourceId: string
): Promise<{ deleted: boolean; source_id: string }> {
  return requestJson(`/api/sources/${encodeURIComponent(sourceId)}`, {
    method: "DELETE",
  });
}

export function fetchSourceSchema(
  sourceId: string,
  refresh = false
): Promise<SourceSchemaResponse> {
  return requestJson<SourceSchemaResponse>(
    `/api/sources/${encodeURIComponent(sourceId)}/schema?refresh=${refresh}`
  );
}

export function fetchLogs(limit = 15): Promise<LogsResponse> {
  return requestJson<LogsResponse>(`/api/logs?limit=${limit}`);
}

export function runQuery(
  sourceId: string,
  prompt: string
): Promise<QueryResponse> {
  // Strictly send only source_id and prompt — never allowlist overrides
  return requestJson<QueryResponse>("/api/query", {
    method: "POST",
    body: JSON.stringify({ source_id: sourceId, prompt }),
  });
}