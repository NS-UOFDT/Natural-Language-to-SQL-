"use client";

import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  Copy,
  Database,
  History,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Trash2,
} from "lucide-react";
import {
  createPostgresSource,
  deleteSource,
  enableSampleDemo,
  fetchHealth,
  fetchLogs,
  fetchSources,
  fetchSourceSchema,
  inspectPostgresTables,
  runQuery,
  type AuditLog,
  type DataSource,
  type DiscoveredTable,
  type HealthResponse,
  type QueryResponse,
  type StarterPrompt,
  type TableSchema,
} from "@/lib/api";
import DynamicChart from "@/components/DynamicChart";

function StatusPill({ label, ok }: { label: string; ok: boolean | null }) {
  const tone =
    ok === null
      ? "border-slate-700 bg-slate-900 text-slate-400"
      : ok
      ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
      : "border-rose-500/30 bg-rose-500/10 text-rose-300";

  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${tone}`}
    >
      <span
        className={`h-1.5 w-1.5 rounded-full ${
          ok === null ? "bg-slate-500" : ok ? "bg-emerald-400" : "bg-rose-400"
        }`}
      />
      {label}
    </span>
  );
}

function logBadgeClass(status: string): string {
  if (status === "success") {
    return "bg-emerald-500/15 text-emerald-300 border-emerald-500/30";
  }
  if (status === "blocked") {
    return "bg-amber-500/15 text-amber-300 border-amber-500/30";
  }
  return "bg-rose-500/15 text-rose-300 border-rose-500/30";
}

function sourceTypeLabel(sourceType: string): string {
  if (sourceType === "sample") return "Demo";
  return "Postgres";
}

export default function QueryWorkbench() {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [sources, setSources] = useState<DataSource[]>([]);
  const [activeSourceId, setActiveSourceId] = useState<string | null>(null);
  const [tables, setTables] = useState<Record<string, TableSchema>>({});
  const [starterPrompts, setStarterPrompts] = useState<StarterPrompt[]>([]);
  const [logs, setLogs] = useState<AuditLog[]>([]);
  const [initializing, setInitializing] = useState(true);
  const [backendError, setBackendError] = useState<string | null>(null);

  const [showOnboarding, setShowOnboarding] = useState(false);
  const [expandedTables, setExpandedTables] = useState<Record<string, boolean>>({});

  // Query execution state
  const [prompt, setPrompt] = useState("");
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<QueryResponse | null>(null);
  const [queryError, setQueryError] = useState<string | null>(null);
  const [showAuditDrawer, setShowAuditDrawer] = useState(true);
  const [copiedSql, setCopiedSql] = useState(false);
  const [refreshingSchema, setRefreshingSchema] = useState(false);

  // Onboarding: Connect PostgreSQL
  const [pgName, setPgName] = useState("");
  const [pgUrl, setPgUrl] = useState("");
  const [pgSchema, setPgSchema] = useState("public");
  const [pgDiscovered, setPgDiscovered] = useState<DiscoveredTable[]>([]);
  const [pgSelected, setPgSelected] = useState<Record<string, boolean>>({});
  const [pgInspecting, setPgInspecting] = useState(false);
  const [pgSaving, setPgSaving] = useState(false);
  const [pgError, setPgError] = useState<string | null>(null);

  // Onboarding: Sample Demo
  const [loadingDemo, setLoadingDemo] = useState(false);
  const [demoError, setDemoError] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);

  const activeSource = sources.find((s) => s.source_id === activeSourceId) ?? null;

  const activateBundle = useCallback(
    (bundle: {
      source: DataSource;
      tables: Record<string, TableSchema>;
      starter_prompts: StarterPrompt[];
    }) => {
      setSources((prev) => {
        const without = prev.filter((s) => s.source_id !== bundle.source.source_id);
        return [bundle.source, ...without];
      });
      setActiveSourceId(bundle.source.source_id);
      setTables(bundle.tables);
      setStarterPrompts(bundle.starter_prompts);
      const firstTable = Object.keys(bundle.tables)[0];
      setExpandedTables(firstTable ? { [firstTable]: true } : {});
      setShowOnboarding(false);
      setResult(null);
      setQueryError(null);
      setPrompt("");
    },
    []
  );

  const loadSourceDetails = useCallback(
    async (sourceId: string, refresh = false) => {
      const data = await fetchSourceSchema(sourceId, refresh);
      setTables(data.tables);
      setStarterPrompts(data.starter_prompts);
      const firstTable = Object.keys(data.tables)[0];
      setExpandedTables((prev) =>
        Object.keys(prev).length > 0 ? prev : firstTable ? { [firstTable]: true } : {}
      );
    },
    []
  );

  const bootstrap = useCallback(async () => {
    setInitializing(true);
    try {
      const [h, s, l] = await Promise.all([
        fetchHealth(),
        fetchSources(),
        fetchLogs(15),
      ]);
      setHealth(h);
      setSources(s.sources);
      setLogs(l.logs);
      setBackendError(null);

      if (s.sources.length > 0) {
        const firstId = s.sources[0].source_id;
        setActiveSourceId(firstId);
        setShowOnboarding(false);
        await loadSourceDetails(firstId, false);
      } else {
        setActiveSourceId(null);
        setTables({});
        setStarterPrompts([]);
        setShowOnboarding(true);
      }
    } catch (err) {
      setBackendError(
        err instanceof Error
          ? err.message
          : "Cannot reach FastAPI backend at http://localhost:8000."
      );
    } finally {
      setInitializing(false);
    }
  }, [loadSourceDetails]);

  useEffect(() => {
    void bootstrap();
  }, [bootstrap]);

  async function handleSelectSource(sourceId: string) {
    setActiveSourceId(sourceId);
    setShowOnboarding(false);
    setResult(null);
    setQueryError(null);
    setExpandedTables({});
    try {
      await loadSourceDetails(sourceId, false);
      setBackendError(null);
    } catch (err) {
      setBackendError(err instanceof Error ? err.message : "Failed to load schema.");
    }
  }

  async function handleRefreshSchema() {
    if (!activeSourceId) return;
    setRefreshingSchema(true);
    try {
      await loadSourceDetails(activeSourceId, true);
      setBackendError(null);
    } catch (err) {
      setBackendError(err instanceof Error ? err.message : "Failed to refresh schema.");
    } finally {
      setRefreshingSchema(false);
    }
  }

  async function handleInspectPostgres() {
    setPgError(null);
    setPgDiscovered([]);
    setPgSelected({});
    if (!pgUrl.trim()) {
      setPgError("Enter a PostgreSQL connection URL first.");
      return;
    }
    setPgInspecting(true);
    try {
      const res = await inspectPostgresTables(pgUrl.trim(), pgSchema.trim() || "public");
      if (res.tables.length === 0) {
        setPgError("No readable tables found in that schema.");
        return;
      }
      setPgDiscovered(res.tables);
      const initialChecks: Record<string, boolean> = {};
      res.tables.forEach((t) => {
        initialChecks[t.table_name] = true;
      });
      setPgSelected(initialChecks);
    } catch (err) {
      setPgError(err instanceof Error ? err.message : "Inspection failed.");
    } finally {
      setPgInspecting(false);
    }
  }

  async function handleSavePostgresSource() {
    setPgError(null);
    const chosen = Object.entries(pgSelected)
      .filter(([, checked]) => checked)
      .map(([tbl]) => tbl);
    if (chosen.length === 0) {
      setPgError("Select at least one table to share.");
      return;
    }
    const label = pgName.trim() || "PostgreSQL Source";
    setPgSaving(true);
    try {
      const bundle = await createPostgresSource({
        display_name: label,
        connection_url: pgUrl.trim(),
        schema_name: pgSchema.trim() || "public",
        allowed_tables: chosen,
      });
      setPgName("");
      setPgUrl("");
      setPgDiscovered([]);
      setPgSelected({});
      activateBundle(bundle);
    } catch (err) {
      setPgError(err instanceof Error ? err.message : "Failed to save source.");
    } finally {
      setPgSaving(false);
    }
  }

  async function handleEnableDemo() {
    setDemoError(null);
    setLoadingDemo(true);
    try {
      const bundle = await enableSampleDemo();
      activateBundle(bundle);
    } catch (err) {
      setDemoError(err instanceof Error ? err.message : "Could not load sample demo.");
    } finally {
      setLoadingDemo(false);
    }
  }

  async function handleDeleteSource(sourceId: string) {
    setDeletingId(sourceId);
    try {
      await deleteSource(sourceId);
      const remaining = sources.filter((s) => s.source_id !== sourceId);
      setSources(remaining);
      setResult(null);
      setQueryError(null);
      if (remaining.length > 0) {
        const nextId = remaining[0].source_id;
        setActiveSourceId(nextId);
        await loadSourceDetails(nextId, false);
      } else {
        setActiveSourceId(null);
        setTables({});
        setStarterPrompts([]);
        setShowOnboarding(true);
      }
    } catch (err) {
      setBackendError(err instanceof Error ? err.message : "Failed to remove source.");
    } finally {
      setDeletingId(null);
    }
  }

  async function handleSubmit(customPrompt?: string) {
    if (!activeSourceId) return;
    const text = (customPrompt ?? prompt).trim();
    if (!text || loading) return;

    setPrompt(text);
    setLoading(true);
    setQueryError(null);

    try {
      const data = await runQuery(activeSourceId, text);
      setResult(data);
      setBackendError(null);
      fetchLogs(15)
        .then((res) => setLogs(res.logs))
        .catch(() => undefined);
    } catch (err) {
      setQueryError(err instanceof Error ? err.message : "Query request failed.");
    } finally {
      setLoading(false);
    }
  }

  async function handleCopySql() {
    if (!result?.sql) return;
    try {
      await navigator.clipboard.writeText(result.sql);
      setCopiedSql(true);
      setTimeout(() => setCopiedSql(false), 1500);
    } catch {
      // Clipboard may be unavailable outside HTTPS/localhost
    }
  }

  const tableEntries = Object.entries(tables);
  const onboardingVisible = !initializing && (showOnboarding || !activeSource);

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <div className="mx-auto grid max-w-7xl grid-cols-1 gap-6 px-4 py-6 lg:grid-cols-[300px_1fr] lg:px-6">
        {/* Left Sidebar */}
        <aside className="space-y-5">
          {/* Brand & Live Health */}
          <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-sky-500/15 text-sky-400 ring-1 ring-sky-500/30">
                <ShieldCheck className="h-5 w-5" />
              </div>
              <div>
                <h1 className="text-sm font-semibold text-slate-100">
                  NL2SQL BI Copilot
                </h1>
                <p className="text-xs text-slate-400">
                  Local {health?.checks.model || "llama3.2:3b"}
                </p>
              </div>
            </div>

            <div className="mt-4 flex flex-wrap gap-1.5">
              <StatusPill label="Audit DB" ok={health?.checks.audit_db ?? null} />
              <StatusPill label="Ollama" ok={health?.checks.ollama ?? null} />
              <StatusPill label="Model" ok={health?.checks.model_available ?? null} />
            </div>

            {backendError && (
              <p className="mt-3 rounded-lg border border-rose-500/30 bg-rose-500/10 p-2 text-xs text-rose-200">
                {backendError}
              </p>
            )}
          </div>

          {/* Data Sources Switcher */}
          <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
            <div className="mb-3 flex items-center justify-between">
              <span className="text-xs font-semibold uppercase tracking-wider text-slate-300">
                Data Sources
              </span>
              <button
                type="button"
                onClick={() => setShowOnboarding(true)}
                className="inline-flex items-center gap-1 rounded-md border border-sky-500/40 bg-sky-500/10 px-2 py-0.5 text-[11px] font-medium text-sky-300 hover:bg-sky-500/20"
              >
                <Plus className="h-3 w-3" />
                Add
              </button>
            </div>

            {sources.length === 0 ? (
              <p className="text-xs text-slate-500">
                No database connected yet.
              </p>
            ) : (
              <div className="space-y-2">
                <select
                  value={activeSourceId ?? ""}
                  onChange={(e) => void handleSelectSource(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-slate-200 focus:border-sky-500 focus:outline-none"
                >
                  {sources.map((src) => (
                    <option key={src.source_id} value={src.source_id}>
                      {src.display_name} ({sourceTypeLabel(src.source_type)})
                    </option>
                  ))}
                </select>

                {activeSource && (
                  <div className="flex items-center justify-between rounded-lg border border-slate-800/80 bg-slate-950/60 px-2.5 py-2 text-[11px]">
                    <span className="text-slate-400">
                      Schema:{" "}
                      <span className="font-mono text-slate-200">
                        {activeSource.schema_name}
                      </span>{" "}
                      · {activeSource.allowed_tables.length} tables
                    </span>
                    <button
                      type="button"
                      disabled={deletingId === activeSource.source_id}
                      onClick={() => void handleDeleteSource(activeSource.source_id)}
                      title="Remove data source"
                      className="rounded p-1 text-slate-500 hover:bg-rose-500/15 hover:text-rose-300 disabled:opacity-50"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Connected Tables Browser */}
          {activeSource && !onboardingVisible && (
            <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
              <div className="mb-3 flex items-center justify-between">
                <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-300">
                  <Database className="h-3.5 w-3.5 text-sky-400" />
                  Connected Tables
                </div>
                <button
                  type="button"
                  onClick={() => void handleRefreshSchema()}
                  disabled={refreshingSchema}
                  aria-label="Refresh tables"
                  className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-200 disabled:opacity-50"
                >
                  <RefreshCw
                    className={`h-3.5 w-3.5 ${refreshingSchema ? "animate-spin" : ""}`}
                  />
                </button>
              </div>

              {tableEntries.length === 0 ? (
                <p className="text-xs text-slate-500">No tables loaded.</p>
              ) : (
                <div className="space-y-1.5">
                  {tableEntries.map(([tableName, meta]) => {
                    const open = Boolean(expandedTables[tableName]);
                    return (
                      <div
                        key={tableName}
                        className="rounded-lg border border-slate-800/80 bg-slate-950/60"
                      >
                        <button
                          type="button"
                          onClick={() =>
                            setExpandedTables((prev) => ({
                              ...prev,
                              [tableName]: !prev[tableName],
                            }))
                          }
                          className="flex w-full items-center justify-between px-2.5 py-2 text-left text-xs font-medium text-slate-200 hover:bg-slate-800/50"
                        >
                          <span className="flex items-center gap-1.5 truncate font-mono">
                            {open ? (
                              <ChevronDown className="h-3.5 w-3.5 shrink-0 text-slate-400" />
                            ) : (
                              <ChevronRight className="h-3.5 w-3.5 shrink-0 text-slate-400" />
                            )}
                            <span className="truncate">{tableName}</span>
                          </span>
                          <span className="text-[10px] text-slate-500">
                            {meta.columns.length} cols
                          </span>
                        </button>

                        {open && (
                          <div className="space-y-1 border-t border-slate-800/80 px-3 py-2 text-[11px]">
                            {meta.columns.map((col) => (
                              <div
                                key={col.name}
                                className="flex items-center justify-between gap-2 font-mono"
                              >
                                <span className="truncate text-slate-300">
                                  {col.name}
                                </span>
                                <span className="shrink-0 text-slate-500">
                                  {col.type}
                                </span>
                              </div>
                            ))}
                            {Object.entries(meta.sample_values).map(([col, vals]) => (
                              <p key={col} className="pt-1 text-[10px] text-slate-400">
                                <span className="text-sky-400">{col}:</span>{" "}
                                {vals.join(", ")}
                              </p>
                            ))}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          {/* Recent Audit History */}
          <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
            <div className="mb-3 flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-300">
              <History className="h-3.5 w-3.5 text-violet-400" />
              Recent Audit Log
            </div>

            {logs.length === 0 ? (
              <p className="text-xs text-slate-500">No executions logged yet.</p>
            ) : (
              <ul className="max-h-[260px] space-y-2 overflow-y-auto pr-1">
                {logs.map((log) => (
                  <li key={log.log_id}>
                    <button
                      type="button"
                      disabled={!activeSource || onboardingVisible}
                      onClick={() => setPrompt(log.user_prompt)}
                      className="w-full rounded-lg border border-slate-800/80 bg-slate-950/60 p-2.5 text-left transition hover:border-slate-600 hover:bg-slate-800/40 disabled:cursor-default disabled:hover:border-slate-800/80"
                    >
                      <p className="line-clamp-2 text-xs text-slate-200">
                        {log.user_prompt}
                      </p>
                      <div className="mt-1.5 flex items-center justify-between gap-2">
                        <span
                          className={`rounded border px-1.5 py-0.5 text-[10px] font-medium uppercase ${logBadgeClass(
                            log.status
                          )}`}
                        >
                          {log.status}
                        </span>
                        <span className="text-[10px] text-slate-500">
                          {log.latency_ms ?? 0}ms · {log.retry_count} retry
                        </span>
                      </div>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </aside>

        {/* Main Workspace */}
        <main className="min-w-0 space-y-5">
          {initializing ? (
            <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-12 text-center text-sm text-slate-400">
              <Loader2 className="mx-auto mb-3 h-6 w-6 animate-spin text-sky-400" />
              Loading workspace...
            </div>
          ) : onboardingVisible ? (
            /* Onboarding / Connect PostgreSQL View */
            <section className="space-y-5">
              <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-6">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <h2 className="text-xl font-semibold text-slate-100">
                      Connect a PostgreSQL Database
                    </h2>
                    <p className="mt-1 max-w-2xl text-xs text-slate-400">
                      Nothing is pre-loaded until you choose. Connect a read-only
                      PostgreSQL database and pick which tables the copilot may read, or
                      load the sample sales dataset to explore. Table access rules are
                      stored server-side and cannot be changed by queries or the AI.
                    </p>
                  </div>
                  {activeSource && (
                    <button
                      type="button"
                      onClick={() => setShowOnboarding(false)}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-slate-200 hover:bg-slate-800"
                    >
                      <ArrowLeft className="h-3.5 w-3.5" />
                      Back to Workspace
                    </button>
                  )}
                </div>
              </div>

              {/* Connect PostgreSQL Card */}
              <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5">
                <div className="flex items-center gap-2.5">
                  <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-sky-500/15 text-sky-400">
                    <Database className="h-4 w-4" />
                  </div>
                  <div>
                    <h3 className="text-sm font-semibold text-slate-100">
                      Connect PostgreSQL
                    </h3>
                    <p className="text-[11px] text-slate-400">
                      Use a read-only database role and choose which tables to expose.
                    </p>
                  </div>
                </div>

                <div className="mt-4 space-y-3">
                  <div>
                    <label className="mb-1 block text-[11px] text-slate-400">
                      Workspace Name
                    </label>
                    <input
                      type="text"
                      value={pgName}
                      onChange={(e) => setPgName(e.target.value)}
                      placeholder="e.g., Production Read Replica"
                      className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 placeholder-slate-500 focus:border-sky-500 focus:outline-none"
                    />
                  </div>

                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-[1fr_140px]">
                    <div>
                      <label className="mb-1 block text-[11px] text-slate-400">
                        Read-Only Connection URL
                      </label>
                      <input
                        type="password"
                        value={pgUrl}
                        onChange={(e) => setPgUrl(e.target.value)}
                        placeholder="postgresql://user:pass@host:5432/dbname"
                        className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-100 placeholder-slate-500 focus:border-sky-500 focus:outline-none"
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-[11px] text-slate-400">
                        Schema
                      </label>
                      <input
                        type="text"
                        value={pgSchema}
                        onChange={(e) => setPgSchema(e.target.value)}
                        placeholder="public"
                        className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-100 placeholder-slate-500 focus:border-sky-500 focus:outline-none"
                      />
                    </div>
                  </div>

                  <button
                    type="button"
                    disabled={pgInspecting || !pgUrl.trim()}
                    onClick={() => void handleInspectPostgres()}
                    className="inline-flex items-center gap-2 rounded-lg border border-sky-500/40 bg-sky-500/15 px-3.5 py-2 text-xs font-medium text-sky-200 hover:bg-sky-500/25 disabled:opacity-50"
                  >
                    {pgInspecting ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Database className="h-3.5 w-3.5" />
                    )}
                    Inspect Tables
                  </button>

                  {pgDiscovered.length > 0 && (
                    <div className="space-y-3 rounded-lg border border-slate-800 bg-slate-950/70 p-3">
                      <div className="flex items-center justify-between text-[11px]">
                        <span className="font-medium text-slate-300">
                          Select Tables ({pgDiscovered.length} found)
                        </span>
                        <div className="flex gap-2">
                          <button
                            type="button"
                            onClick={() => {
                              const all: Record<string, boolean> = {};
                              pgDiscovered.forEach((t) => {
                                all[t.table_name] = true;
                              });
                              setPgSelected(all);
                            }}
                            className="text-sky-400 hover:underline"
                          >
                            All
                          </button>
                          <button
                            type="button"
                            onClick={() => setPgSelected({})}
                            className="text-slate-400 hover:underline"
                          >
                            Clear
                          </button>
                        </div>
                      </div>

                      <div className="max-h-48 space-y-1.5 overflow-y-auto pr-1">
                        {pgDiscovered.map((tbl) => (
                          <label
                            key={tbl.table_name}
                            className="flex cursor-pointer items-center justify-between rounded border border-slate-800 px-2.5 py-1.5 text-xs hover:bg-slate-900"
                          >
                            <span className="flex items-center gap-2 font-mono text-slate-200">
                              <input
                                type="checkbox"
                                checked={Boolean(pgSelected[tbl.table_name])}
                                onChange={(e) =>
                                  setPgSelected((prev) => ({
                                    ...prev,
                                    [tbl.table_name]: e.target.checked,
                                  }))
                                }
                                className="rounded border-slate-600 bg-slate-900 text-sky-500"
                              />
                              {tbl.table_name}
                            </span>
                            <span className="text-[10px] text-slate-500">
                              {tbl.table_type}
                            </span>
                          </label>
                        ))}
                      </div>

                      <button
                        type="button"
                        disabled={pgSaving}
                        onClick={() => void handleSavePostgresSource()}
                        className="inline-flex w-full items-center justify-center gap-2 rounded-lg bg-sky-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-sky-400 disabled:opacity-50"
                      >
                        {pgSaving ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <ShieldCheck className="h-3.5 w-3.5" />
                        )}
                        Connect & Open Workspace
                      </button>
                    </div>
                  )}

                  {pgError && (
                    <p className="rounded-lg border border-rose-500/30 bg-rose-500/10 p-2 text-xs text-rose-200">
                      {pgError}
                    </p>
                  )}
                </div>
              </div>

              {/* Opt-in Sample Demo */}
              <div className="rounded-xl border border-dashed border-slate-700 bg-slate-900/40 p-5">
                <div className="flex flex-wrap items-center justify-between gap-4">
                  <div className="flex items-start gap-3">
                    <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-violet-500/15 text-violet-300">
                      <Sparkles className="h-4 w-4" />
                    </div>
                    <div>
                      <h3 className="text-sm font-semibold text-slate-100">
                        Just exploring? Load the sample dataset
                      </h3>
                      <p className="mt-0.5 text-xs text-slate-400">
                        Attaches the pre-seeded sales tables on demand so you can test
                        joins, charts, and security blocks immediately.
                      </p>
                    </div>
                  </div>
                  <button
                    type="button"
                    disabled={loadingDemo}
                    onClick={() => void handleEnableDemo()}
                    className="inline-flex items-center gap-2 rounded-lg border border-violet-500/40 bg-violet-500/15 px-4 py-2 text-xs font-semibold text-violet-200 hover:bg-violet-500/25 disabled:opacity-50"
                  >
                    {loadingDemo ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Sparkles className="h-3.5 w-3.5" />
                    )}
                    Try Sample Demo
                  </button>
                </div>
                {demoError && (
                  <p className="mt-3 rounded-lg border border-rose-500/30 bg-rose-500/10 p-2 text-xs text-rose-200">
                    {demoError}
                  </p>
                )}
              </div>
            </section>
          ) : (
            /* Active BI Query Workspace */
            <>
              <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h2 className="text-lg font-semibold text-slate-100">
                      Ask {activeSource?.display_name}
                    </h2>
                    <p className="text-xs text-slate-400">
                      Reads only from{" "}
                      <span className="font-mono text-slate-300">
                        {activeSource?.allowed_tables.join(", ")}
                      </span>{" "}
                      via server-enforced sqlglot read-only checks.
                    </p>
                  </div>
                  <span className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1 text-[11px] font-medium text-slate-300">
                    Ctrl + Enter to run
                  </span>
                </div>

                <div className="mt-4">
                  <textarea
                    rows={3}
                    value={prompt}
                    onChange={(e) => setPrompt(e.target.value)}
                    onKeyDown={(e) => {
                      if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
                        e.preventDefault();
                        void handleSubmit();
                      }
                    }}
                    placeholder="Ask a question about the connected tables..."
                    className="w-full resize-none rounded-lg border border-slate-700 bg-slate-950 px-3.5 py-3 text-sm text-slate-100 placeholder-slate-500 focus:border-sky-500 focus:outline-none focus:ring-1 focus:ring-sky-500/40"
                  />

                  <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
                    <div className="flex flex-wrap gap-1.5">
                      {starterPrompts.map((item) => (
                        <button
                          key={item.label}
                          type="button"
                          disabled={loading}
                          onClick={() => void handleSubmit(item.prompt)}
                          className="rounded-full border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-300 transition hover:border-sky-500/50 hover:text-sky-200 disabled:opacity-50"
                        >
                          {item.label}
                        </button>
                      ))}
                    </div>

                    <button
                      type="button"
                      disabled={loading || prompt.trim().length < 2}
                      onClick={() => void handleSubmit()}
                      className="inline-flex items-center gap-2 rounded-lg bg-sky-500 px-4 py-2 text-sm font-semibold text-slate-950 transition hover:bg-sky-400 disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      {loading ? (
                        <>
                          <Loader2 className="h-4 w-4 animate-spin" />
                          Generating...
                        </>
                      ) : (
                        <>
                          <Play className="h-4 w-4" />
                          Run Query
                        </>
                      )}
                    </button>
                  </div>
                </div>

                {queryError && (
                  <div className="mt-4 flex items-start gap-2 rounded-lg border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-200">
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
                    <span>{queryError}</span>
                  </div>
                )}
              </section>

              {loading && !result && (
                <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-10 text-center text-sm text-slate-400">
                  <Loader2 className="mx-auto mb-3 h-6 w-6 animate-spin text-sky-400" />
                  Running local Ollama inference and AST validation...
                </div>
              )}

              {result && (
                <section className="space-y-4">
                  <div
                    className={`rounded-xl border p-4 ${
                      result.status === "info"
                        ? "border-sky-500/30 bg-sky-500/5"
                        : result.status === "success"
                        ? "border-emerald-500/30 bg-emerald-500/5"
                        : result.status === "blocked"
                        ? "border-amber-500/40 bg-amber-500/10"
                        : "border-rose-500/40 bg-rose-500/10"
                    }`}
                  >
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="flex items-start gap-2.5">
                        {result.status === "success" || result.status === "info" ? (
                          <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0 text-emerald-400" />
                        ) : result.status === "blocked" ? (
                          <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-amber-400" />
                        ) : (
                          <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-rose-400" />
                        )}
                        <div>
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="text-sm font-semibold capitalize text-slate-100">
                              {result.status === "blocked"
                                ? "Blocked by Security Firewall"
                                : result.status === "success"
                                ? "Query Executed"
                                : result.status === "info"
                                ? "Answer (no query run)"
                                : "Execution Failed"}
                            </span>
                            {result.log_id !== null && (
                              <span className="rounded bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                                log #{result.log_id}
                              </span>
                            )}
                          </div>
                          <p className="whitespace-pre-line mt-1 text-xs text-slate-300">
                            {result.explanation}
                          </p>
                          {result.error && (
                            <p className="mt-1.5 font-mono text-xs text-amber-200">
                              {result.error}
                            </p>
                          )}
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center gap-2 text-xs text-slate-300">
                        <span className="inline-flex items-center gap-1 rounded-md border border-slate-700/80 bg-slate-950/70 px-2 py-1 font-mono">
                          <Clock className="h-3 w-3 text-slate-400" />
                          {result.latency_ms} ms
                        </span>
                        <span className="rounded-md border border-slate-700/80 bg-slate-950/70 px-2 py-1 font-mono">
                          {result.row_count} rows
                        </span>
                        <span className="rounded-md border border-slate-700/80 bg-slate-950/70 px-2 py-1 font-mono">
                          {result.retry_count}{" "}
                          {result.retry_count === 1 ? "retry" : "retries"}
                        </span>
                      </div>
                    </div>

                    {result.referenced_tables.length > 0 && (
                      <div className="mt-3 flex flex-wrap items-center gap-1.5">
                        <span className="text-[11px] text-slate-400">Tables:</span>
                        {result.referenced_tables.map((tbl) => (
                          <span
                            key={tbl}
                            className="rounded border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 font-mono text-[11px] text-sky-300"
                          >
                            {tbl}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>

                  {result.status === "success" && (
                    <DynamicChart
                      key={`${result.log_id ?? "local"}-${result.latency_ms}`}
                      columns={result.columns}
                      rows={result.rows}
                      chart={result.chart}
                    />
                  )}

                  <div className="rounded-xl border border-slate-800 bg-slate-900/70">
                    <button
                      type="button"
                      onClick={() => setShowAuditDrawer((prev) => !prev)}
                      className="flex w-full items-center justify-between px-4 py-3 text-left text-xs font-semibold uppercase tracking-wider text-slate-300 hover:bg-slate-800/40"
                    >
                      <span className="flex items-center gap-2">
                        {showAuditDrawer ? (
                          <ChevronDown className="h-4 w-4 text-slate-400" />
                        ) : (
                          <ChevronRight className="h-4 w-4 text-slate-400" />
                        )}
                        SQL Audit & Retry Trace ({result.attempts.length}{" "}
                        {result.attempts.length === 1 ? "step" : "steps"})
                      </span>
                    </button>

                    {showAuditDrawer && (
                      <div className="space-y-4 border-t border-slate-800 p-4">
                        {result.sql && (
                          <div>
                            <div className="mb-1.5 flex items-center justify-between">
                              <span className="text-[11px] font-medium text-slate-400">
                                {result.status === "blocked"
                                  ? "Intercepted SQL"
                                  : "Sanitized Executed SQL"}
                              </span>
                              <button
                                type="button"
                                onClick={() => void handleCopySql()}
                                className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-[11px] text-slate-300 hover:bg-slate-800"
                              >
                                {copiedSql ? (
                                  <>
                                    <Check className="h-3 w-3 text-emerald-400" />
                                    Copied
                                  </>
                                ) : (
                                  <>
                                    <Copy className="h-3 w-3" />
                                    Copy
                                  </>
                                )}
                              </button>
                            </div>
                            <pre className="overflow-x-auto rounded-lg border border-slate-800 bg-slate-950 p-3 font-mono text-xs text-sky-200">
                              <code>{result.sql}</code>
                            </pre>
                          </div>
                        )}

                        {result.attempts.length > 0 && (
                          <div className="space-y-2">
                            <span className="text-[11px] font-medium text-slate-400">
                              Execution Pipeline Trace
                            </span>
                            {result.attempts.map((step, idx) => (
                              <div
                                key={`${step.attempt}-${step.stage}-${idx}`}
                                className="rounded-lg border border-slate-800 bg-slate-950/70 p-3 text-xs"
                              >
                                <div className="flex flex-wrap items-center justify-between gap-2">
                                  <span className="font-mono font-medium text-slate-200">
                                    Attempt #{step.attempt} · {step.stage}
                                  </span>
                                  <span
                                    className={`rounded border px-1.5 py-0.5 text-[10px] font-medium uppercase ${logBadgeClass(
                                      step.status
                                    )}`}
                                  >
                                    {step.status}
                                  </span>
                                </div>
                                {step.detail && (
                                  <p className="mt-1.5 text-slate-400">{step.detail}</p>
                                )}
                                {step.sql && step.sql !== result.sql && (
                                  <pre className="mt-2 overflow-x-auto rounded border border-slate-800/80 bg-slate-900 p-2 font-mono text-[11px] text-slate-300">
                                    <code>{step.sql}</code>
                                  </pre>
                                )}
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                </section>
              )}
            </>
          )}
        </main>
      </div>
    </div>
  );
}