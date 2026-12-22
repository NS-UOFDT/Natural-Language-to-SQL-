"use client";

import { useMemo, useState } from "react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  BarChart3,
  Download,
  LineChart as LineChartIcon,
  PieChart as PieChartIcon,
  Table2,
  TrendingUp,
} from "lucide-react";
import type { ChartConfig, ChartKind, QueryCellValue } from "@/lib/api";

interface DynamicChartProps {
  columns: string[];
  rows: Record<string, QueryCellValue>[];
  chart: ChartConfig;
}

const CHART_COLORS = [
  "#38bdf8", // sky-400
  "#34d399", // emerald-400
  "#a78bfa", // violet-400
  "#fbbf24", // amber-400
  "#fb7185", // rose-400
  "#22d3ee", // cyan-400
  "#f97316", // orange-500
  "#818cf8", // indigo-400
];

const VIEW_OPTIONS: { kind: ChartKind; label: string; Icon: typeof BarChart3 }[] = [
  { kind: "bar", label: "Bar", Icon: BarChart3 },
  { kind: "line", label: "Line", Icon: LineChartIcon },
  { kind: "area", label: "Area", Icon: TrendingUp },
  { kind: "pie", label: "Pie", Icon: PieChartIcon },
  { kind: "table", label: "Table", Icon: Table2 },
];

function toNumber(val: QueryCellValue): number | null {
  if (typeof val === "number" && Number.isFinite(val)) return val;
  if (typeof val === "string" && val.trim() !== "") {
    const parsed = Number(val);
    if (Number.isFinite(parsed)) return parsed;
  }
  return null;
}

function formatNumber(val: number): string {
  return new Intl.NumberFormat("en-US", {
    maximumFractionDigits: Math.abs(val) < 10 ? 2 : 1,
  }).format(val);
}

function formatAxisTick(val: unknown): string {
  const num = typeof val === "number" ? val : Number(val);
  if (!Number.isFinite(num)) return String(val ?? "");
  return new Intl.NumberFormat("en-US", {
    notation: "compact",
    maximumFractionDigits: 1,
  }).format(num);
}

function escapeCsvCell(value: QueryCellValue): string {
  if (value === null || value === undefined) return "";
  let str = String(value);
  // Mitigate spreadsheet formula injection for string values starting with formula prefixes
  if (
    typeof value === "string" &&
    /^[=+\-@\t\r]/.test(str) &&
    Number.isNaN(Number(str))
  ) {
    str = `'${str}`;
  }
  if (/[",\n\r]/.test(str)) {
    return `"${str.replace(/"/g, '""')}"`;
  }
  return str;
}

export default function DynamicChart({
  columns,
  rows,
  chart,
}: DynamicChartProps) {
  const numericCols = useMemo(() => {
    if (rows.length === 0) return [];
    return columns.filter((col) =>
      rows.slice(0, 10).some((row) => toNumber(row[col]) !== null)
    );
  }, [columns, rows]);

  const defaultX = useMemo(() => {
    if (chart.x_axis && columns.includes(chart.x_axis)) return chart.x_axis;
    const nonNum = columns.find((col) => !numericCols.includes(col));
    return nonNum ?? columns[0] ?? "";
  }, [chart.x_axis, columns, numericCols]);

  const defaultY = useMemo(() => {
    if (chart.y_axis && numericCols.includes(chart.y_axis)) return chart.y_axis;
    return numericCols[0] ?? "";
  }, [chart.y_axis, numericCols]);

  const canPlot = rows.length > 0 && Boolean(defaultX) && Boolean(defaultY);
  const initialKind: ChartKind = canPlot ? chart.type : "table";

  const [view, setView] = useState<ChartKind>(initialKind);
  const [xKey, setXKey] = useState<string>(defaultX);
  const [yKey, setYKey] = useState<string>(defaultY);

  const normalizedData = useMemo(() => {
    return rows.map((row) => {
      const yNum = toNumber(row[yKey]);
      return {
        label: row[xKey] === null || row[xKey] === undefined ? "(null)" : String(row[xKey]),
        value: yNum ?? 0,
      };
    });
  }, [rows, xKey, yKey]);

  // Recharts 3 style: attach per-slice `fill` directly on data items instead of <Cell>
  const pieData = useMemo(() => {
    return normalizedData.slice(0, 10).map((item, idx) => ({
      ...item,
      fill: CHART_COLORS[idx % CHART_COLORS.length],
    }));
  }, [normalizedData]);

  const singleKpi = useMemo(() => {
    if (rows.length !== 1 || numericCols.length === 0) return null;
    const col = numericCols[0];
    const num = toNumber(rows[0][col]);
    if (num === null) return null;
    return { label: col, value: formatNumber(num) };
  }, [rows, numericCols]);

  function handleExportCsv() {
    if (columns.length === 0 || rows.length === 0) return;
    const header = columns.map((col) => escapeCsvCell(col)).join(",");
    const body = rows.map((row) =>
      columns.map((col) => escapeCsvCell(row[col] ?? null)).join(",")
    );
    const csv = [header, ...body].join("\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.setAttribute("download", "bi-copilot-results.csv");
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  }

  if (rows.length === 0) {
    return (
      <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-8 text-center text-sm text-slate-400">
        Query succeeded, but returned 0 matching rows.
      </div>
    );
  }

  const tooltipStyle = {
    backgroundColor: "#0f172a",
    borderColor: "#334155",
    borderRadius: "0.5rem",
    fontSize: "0.75rem",
    color: "#f8fafc",
  };

  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
      {/* Toolbar */}
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-1 rounded-lg border border-slate-800 bg-slate-950 p-1">
          {VIEW_OPTIONS.map(({ kind, label, Icon }) => {
            const disabled = kind !== "table" && !canPlot;
            const active = view === kind;
            return (
              <button
                key={kind}
                type="button"
                disabled={disabled}
                onClick={() => setView(kind)}
                className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium transition ${
                  active
                    ? "bg-sky-500/20 text-sky-300 ring-1 ring-sky-500/40"
                    : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
                } ${disabled ? "cursor-not-allowed opacity-35" : ""}`}
              >
                <Icon className="h-3.5 w-3.5" />
                {label}
              </button>
            );
          })}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {view !== "table" && canPlot && (
            <>
              <label className="flex items-center gap-1.5 text-xs text-slate-400">
                X
                <select
                  value={xKey}
                  onChange={(e) => setXKey(e.target.value)}
                  className="rounded-md border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-200 focus:border-sky-500 focus:outline-none"
                >
                  {columns.map((col) => (
                    <option key={col} value={col}>
                      {col}
                    </option>
                  ))}
                </select>
              </label>

              <label className="flex items-center gap-1.5 text-xs text-slate-400">
                Y
                <select
                  value={yKey}
                  onChange={(e) => setYKey(e.target.value)}
                  className="rounded-md border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-200 focus:border-sky-500 focus:outline-none"
                >
                  {numericCols.map((col) => (
                    <option key={col} value={col}>
                      {col}
                    </option>
                  ))}
                </select>
              </label>
            </>
          )}

          <button
            type="button"
            onClick={handleExportCsv}
            className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs font-medium text-slate-200 transition hover:border-slate-500 hover:bg-slate-800"
          >
            <Download className="h-3.5 w-3.5" />
            CSV
          </button>
        </div>
      </div>

      {/* Single-row KPI callout */}
      {singleKpi && view === "table" && (
        <div className="mb-4 rounded-lg border border-sky-500/20 bg-sky-500/5 px-4 py-3">
          <p className="text-xs font-medium uppercase tracking-wider text-slate-400">
            {singleKpi.label}
          </p>
          <p className="mt-1 font-mono text-3xl font-semibold text-sky-300">
            {singleKpi.value}
          </p>
        </div>
      )}

      {/* Visualization Canvas */}
      {view !== "table" && canPlot ? (
        <div className="w-full min-w-0">
          {view === "pie" && normalizedData.length > 10 && (
            <p className="mb-2 text-xs text-amber-300/90">
              Showing first 10 slices in pie view. Switch to Table or Bar to view all{" "}
              {normalizedData.length} rows.
            </p>
          )}
          <div className="h-[340px] w-full min-w-0">
            <ResponsiveContainer width="100%" height="100%">
              {view === "bar" ? (
                <BarChart
                  data={normalizedData}
                  margin={{ top: 10, right: 20, left: 8, bottom: 28 }}
                >
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis
                    dataKey="label"
                    stroke="#94a3b8"
                    fontSize={11}
                    angle={normalizedData.length > 6 ? -25 : 0}
                    textAnchor={normalizedData.length > 6 ? "end" : "middle"}
                    height={normalizedData.length > 6 ? 60 : 32}
                  />
                  <YAxis
                    stroke="#94a3b8"
                    fontSize={11}
                    tickFormatter={formatAxisTick}
                  />
                  <Tooltip
                    contentStyle={tooltipStyle}
                    formatter={(value) => {
                      const num = typeof value === "number" ? value : Number(value);
                      return Number.isFinite(num)
                        ? formatNumber(num)
                        : String(value ?? "");
                    }}
                  />
                  <Legend wrapperStyle={{ fontSize: "12px" }} />
                  <Bar
                    dataKey="value"
                    name={yKey}
                    fill="#38bdf8"
                    radius={[4, 4, 0, 0]}
                    isAnimationActive={false}
                  />
                </BarChart>
              ) : view === "line" ? (
                <LineChart
                  data={normalizedData}
                  margin={{ top: 10, right: 20, left: 8, bottom: 28 }}
                >
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis
                    dataKey="label"
                    stroke="#94a3b8"
                    fontSize={11}
                    angle={normalizedData.length > 6 ? -25 : 0}
                    textAnchor={normalizedData.length > 6 ? "end" : "middle"}
                    height={normalizedData.length > 6 ? 60 : 32}
                  />
                  <YAxis
                    stroke="#94a3b8"
                    fontSize={11}
                    tickFormatter={formatAxisTick}
                  />
                  <Tooltip
                    contentStyle={tooltipStyle}
                    formatter={(value) => {
                      const num = typeof value === "number" ? value : Number(value);
                      return Number.isFinite(num)
                        ? formatNumber(num)
                        : String(value ?? "");
                    }}
                  />
                  <Legend wrapperStyle={{ fontSize: "12px" }} />
                  <Line
                    type="monotone"
                    dataKey="value"
                    name={yKey}
                    stroke="#34d399"
                    strokeWidth={2}
                    dot={{ r: 3 }}
                    isAnimationActive={false}
                  />
                </LineChart>
              ) : view === "area" ? (
                <AreaChart
                  data={normalizedData}
                  margin={{ top: 10, right: 20, left: 8, bottom: 28 }}
                >
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis
                    dataKey="label"
                    stroke="#94a3b8"
                    fontSize={11}
                    angle={normalizedData.length > 6 ? -25 : 0}
                    textAnchor={normalizedData.length > 6 ? "end" : "middle"}
                    height={normalizedData.length > 6 ? 60 : 32}
                  />
                  <YAxis
                    stroke="#94a3b8"
                    fontSize={11}
                    tickFormatter={formatAxisTick}
                  />
                  <Tooltip
                    contentStyle={tooltipStyle}
                    formatter={(value) => {
                      const num = typeof value === "number" ? value : Number(value);
                      return Number.isFinite(num)
                        ? formatNumber(num)
                        : String(value ?? "");
                    }}
                  />
                  <Legend wrapperStyle={{ fontSize: "12px" }} />
                  <Area
                    type="monotone"
                    dataKey="value"
                    name={yKey}
                    stroke="#a78bfa"
                    fill="#a78bfa"
                    fillOpacity={0.22}
                    isAnimationActive={false}
                  />
                </AreaChart>
              ) : (
                <PieChart>
                  <Tooltip
                    contentStyle={tooltipStyle}
                    formatter={(value) => {
                      const num = typeof value === "number" ? value : Number(value);
                      return Number.isFinite(num)
                        ? formatNumber(num)
                        : String(value ?? "");
                    }}
                  />
                  <Legend wrapperStyle={{ fontSize: "12px" }} />
                  <Pie
                    data={pieData}
                    dataKey="value"
                    nameKey="label"
                    cx="50%"
                    cy="50%"
                    outerRadius={110}
                    stroke="#0f172a"
                    strokeWidth={2}
                    isAnimationActive={false}
                  />
                </PieChart>
              )}
            </ResponsiveContainer>
          </div>
        </div>
      ) : (
        /* Data Table View */
        <div className="max-h-[420px] overflow-auto rounded-lg border border-slate-800">
          <table className="w-full border-collapse text-left text-xs">
            <thead className="sticky top-0 bg-slate-950 text-slate-300">
              <tr>
                {columns.map((col) => (
                  <th
                    key={col}
                    className="whitespace-nowrap border-b border-slate-800 px-3 py-2.5 font-semibold"
                  >
                    {col}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {rows.map((row, rowIdx) => (
                <tr key={rowIdx} className="hover:bg-slate-800/40">
                  {columns.map((col) => {
                    const cell = row[col];
                    const isNum = typeof cell === "number";
                    return (
                      <td
                        key={col}
                        className={`whitespace-nowrap px-3 py-2 ${
                          isNum ? "font-mono text-sky-300" : "text-slate-200"
                        }`}
                      >
                        {cell === null || cell === undefined
                          ? "—"
                          : isNum
                          ? formatNumber(cell)
                          : String(cell)}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}