"use client";

/**
 * Analytics Builder visuals that the generic chart doesn't cover: a two-way heatmap,
 * a squarified treemap and a pivot table. Shared by Custom Report and Auto Report (AskBI).
 * Colours come from theme tokens so light, dark and AI themes all work.
 */

import * as React from "react";

import { cn } from "@/lib/utils";

type Row = Record<string, unknown>;
type Format = (value: number) => string;

const MAX_ROWS = 15;
const MAX_COLUMNS = 12;

const num = (value: unknown): number | null => {
  const n = typeof value === "number" ? value : value == null || value === "" ? NaN : Number(value);
  return Number.isFinite(n) ? n : null;
};

/** Columns that hold labels (text) rather than numbers, in result order. */
export function categoryColumns(columns: string[], rows: Row[], exclude: string[] = []): string[] {
  return columns.filter(
    (column) =>
      !exclude.includes(column) &&
      rows.slice(0, 25).some((row) => typeof row[column] === "string" && row[column] !== ""),
  );
}

/** Distinct labels of a column, largest total first, capped (the rest folded into "Other"). */
function rankedLabels(rows: Row[], key: string, valueKey: string, cap: number): { labels: string[]; folded: boolean } {
  const totals = new Map<string, number>();
  for (const row of rows) {
    const label = String(row[key] ?? "—");
    totals.set(label, (totals.get(label) ?? 0) + Math.abs(num(row[valueKey]) ?? 0));
  }
  const labels = [...totals.entries()].sort((a, b) => b[1] - a[1]).map(([label]) => label);
  return { labels: labels.slice(0, cap), folded: labels.length > cap };
}

export interface PivotData {
  rowLabels: string[];
  columnLabels: string[];
  cells: Map<string, number | null>;
  rowTotals: Map<string, number>;
  columnTotals: Map<string, number>;
  grandTotal: number;
  truncated: boolean;
}

/** Cross-tab of value by two label columns. Totals only make sense for additive metrics. */
export function pivot(rows: Row[], rowKey: string, columnKey: string, valueKey: string): PivotData {
  const rowsRanked = rankedLabels(rows, rowKey, valueKey, MAX_ROWS * 2);
  const columnsRanked = rankedLabels(rows, columnKey, valueKey, MAX_COLUMNS);
  const cells = new Map<string, number | null>();
  const rowTotals = new Map<string, number>();
  const columnTotals = new Map<string, number>();
  let grandTotal = 0;
  for (const row of rows) {
    const r = String(row[rowKey] ?? "—");
    const c = String(row[columnKey] ?? "—");
    const value = num(row[valueKey]);
    if (value == null) continue;
    rowTotals.set(r, (rowTotals.get(r) ?? 0) + value);
    columnTotals.set(c, (columnTotals.get(c) ?? 0) + value);
    grandTotal += value;
    const key = `${r}\u0000${c}`;
    cells.set(key, (cells.get(key) ?? 0) + value);
  }
  return {
    rowLabels: rowsRanked.labels,
    columnLabels: columnsRanked.labels,
    cells,
    rowTotals,
    columnTotals,
    grandTotal,
    truncated: rowsRanked.folded || columnsRanked.folded,
  };
}

const cellKey = (row: string, column: string) => `${row}\u0000${column}`;

export function MatrixHeatmap({
  rows,
  rowKey,
  columnKey,
  valueKey,
  format,
  exact = format,
  onPick,
  highlight,
}: {
  rows: Row[];
  rowKey: string;
  columnKey: string;
  valueKey: string;
  format: Format;
  exact?: Format;
  /** Click a row label (the first field) — drill or cross-filter. */
  onPick?: (rowLabel: string) => void;
  highlight?: string | null;
}) {
  const data = React.useMemo(() => pivot(rows, rowKey, columnKey, valueKey), [rows, rowKey, columnKey, valueKey]);
  const shownRows = data.rowLabels.slice(0, MAX_ROWS);
  const max = Math.max(1, ...[...data.cells.values()].map((v) => Math.abs(v ?? 0)));
  return (
    <div className="space-y-2">
      <div className="overflow-auto rounded-xl border border-border/60">
        <table className="w-full border-separate border-spacing-0 text-[11px]">
          <thead>
            <tr>
              <th className="sticky left-0 z-10 bg-surface-raised px-2 py-2 text-left font-semibold text-muted-foreground">
                {pretty(rowKey)} \ {pretty(columnKey)}
              </th>
              {data.columnLabels.map((column) => (
                <th key={column} className="whitespace-nowrap bg-surface-raised px-2 py-2 text-center font-semibold text-muted-foreground" title={column}>
                  {column.length > 14 ? `${column.slice(0, 13)}…` : column}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {shownRows.map((row) => (
              <tr key={row}>
                <th
                  scope="row"
                  className={cn(
                    "sticky left-0 z-10 whitespace-nowrap bg-surface-raised px-2 py-1.5 text-left font-medium",
                    highlight === row && "text-primary",
                  )}
                >
                  {onPick ? (
                    <button type="button" className="hover:underline" onClick={() => onPick(row)} title={`Pick ${row}`}>
                      {row}
                    </button>
                  ) : (
                    row
                  )}
                </th>
                {data.columnLabels.map((column) => {
                  const value = data.cells.get(cellKey(row, column)) ?? null;
                  const intensity = value == null ? 0 : Math.abs(value) / max;
                  return (
                    <td
                      key={column}
                      title={value == null ? `${row} · ${column}: no data` : `${row} · ${column}: ${exact(value)}`}
                      className="border-l border-t border-background/70 px-1.5 py-1.5 text-center tabular-nums"
                      style={{
                        background: value == null ? undefined : `hsl(var(--primary) / ${(0.08 + intensity * 0.72).toFixed(3)})`,
                        color: intensity > 0.55 ? "hsl(var(--primary-foreground))" : undefined,
                      }}
                    >
                      {value == null ? <span className="text-muted-foreground/60">·</span> : format(value)}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] text-muted-foreground">
        <span className="flex items-center gap-1.5">
          Low
          <span className="h-2 w-24 rounded-full" style={{ background: "linear-gradient(90deg, hsl(var(--primary) / 0.08), hsl(var(--primary) / 0.8))" }} />
          High
        </span>
        {data.truncated || data.rowLabels.length > shownRows.length ? (
          <span>Showing the largest {shownRows.length} × {data.columnLabels.length}; see the table for every value.</span>
        ) : null}
      </div>
    </div>
  );
}

export function PivotTable({
  rows,
  rowKey,
  columnKey,
  valueKey,
  format,
  showTotals,
}: {
  rows: Row[];
  rowKey: string;
  columnKey: string;
  valueKey: string;
  format: Format;
  /** Only for additive metrics; a sum of averages or percentages would mislead. */
  showTotals: boolean;
}) {
  const data = React.useMemo(() => pivot(rows, rowKey, columnKey, valueKey), [rows, rowKey, columnKey, valueKey]);
  return (
    <div className="max-h-[420px] overflow-auto rounded-xl border border-border/50">
      <table className="w-full text-left text-xs">
        <thead className="sticky top-0 z-10 bg-surface-raised">
          <tr>
            <th className="whitespace-nowrap border-b border-border px-3 py-2 font-semibold">{pretty(rowKey)}</th>
            {data.columnLabels.map((column) => (
              <th key={column} className="whitespace-nowrap border-b border-border px-3 py-2 text-right font-semibold">
                {column}
              </th>
            ))}
            {showTotals ? <th className="whitespace-nowrap border-b border-l border-border px-3 py-2 text-right font-semibold">Total</th> : null}
          </tr>
        </thead>
        <tbody>
          {data.rowLabels.map((row) => (
            <tr key={row} className="odd:bg-muted/20">
              <th scope="row" className="whitespace-nowrap border-b border-border/40 px-3 py-1.5 font-medium">
                {row}
              </th>
              {data.columnLabels.map((column) => {
                const value = data.cells.get(cellKey(row, column));
                return (
                  <td key={column} className="whitespace-nowrap border-b border-border/40 px-3 py-1.5 text-right tabular-nums">
                    {value == null ? "—" : format(value)}
                  </td>
                );
              })}
              {showTotals ? (
                <td className="whitespace-nowrap border-b border-l border-border/40 px-3 py-1.5 text-right font-semibold tabular-nums">
                  {format(data.rowTotals.get(row) ?? 0)}
                </td>
              ) : null}
            </tr>
          ))}
        </tbody>
        {showTotals ? (
          <tfoot className="sticky bottom-0 bg-surface-raised">
            <tr className="font-semibold">
              <td className="border-t border-border px-3 py-2">{data.truncated ? "Total of shown" : "Total"}</td>
              {data.columnLabels.map((column) => (
                <td key={column} className="border-t border-border px-3 py-2 text-right tabular-nums">
                  {format(data.columnTotals.get(column) ?? 0)}
                </td>
              ))}
              <td className="border-l border-t border-border px-3 py-2 text-right tabular-nums">{format(data.grandTotal)}</td>
            </tr>
          </tfoot>
        ) : null}
      </table>
      {data.truncated ? (
        <p className="px-3 py-2 text-[10px] text-muted-foreground">
          Showing the largest {data.rowLabels.length} rows × {data.columnLabels.length} columns.
        </p>
      ) : null}
    </div>
  );
}

export interface TreemapRect {
  label: string;
  value: number;
  x: number;
  y: number;
  w: number;
  h: number;
}

/** Squarified treemap layout (Bruls et al.): rectangles close to square, area ∝ value. */
export function squarify(items: Array<{ label: string; value: number }>, width: number, height: number): TreemapRect[] {
  const positive = items.filter((item) => item.value > 0).sort((a, b) => b.value - a.value);
  const total = positive.reduce((sum, item) => sum + item.value, 0);
  if (!total) return [];
  const scale = (width * height) / total;
  const queue = positive.map((item) => ({ ...item, area: item.value * scale }));
  const rects: TreemapRect[] = [];
  let x = 0;
  let y = 0;
  let w = width;
  let h = height;
  const worst = (row: typeof queue, side: number) => {
    const sum = row.reduce((s, r) => s + r.area, 0);
    return Math.max(...row.map((r) => Math.max((side * side * r.area) / (sum * sum), (sum * sum) / (side * side * r.area))));
  };
  const place = (row: typeof queue) => {
    const sum = row.reduce((s, r) => s + r.area, 0);
    if (w >= h) {
      const stripe = sum / h;
      let offset = y;
      for (const r of row) {
        const size = r.area / stripe;
        rects.push({ label: r.label, value: r.value, x, y: offset, w: stripe, h: size });
        offset += size;
      }
      x += stripe;
      w -= stripe;
    } else {
      const stripe = sum / w;
      let offset = x;
      for (const r of row) {
        const size = r.area / stripe;
        rects.push({ label: r.label, value: r.value, x: offset, y, w: size, h: stripe });
        offset += size;
      }
      y += stripe;
      h -= stripe;
    }
  };
  let row: typeof queue = [];
  while (queue.length) {
    const next = queue[0]!;
    const side = Math.min(w, h);
    if (!row.length || worst(row, side) >= worst([...row, next], side)) {
      row.push(next);
      queue.shift();
    } else {
      place(row);
      row = [];
    }
  }
  if (row.length) place(row);
  return rects;
}

export function Treemap({
  items,
  format,
  exact = format,
  title,
  onPick,
  highlight,
  color,
}: {
  items: Array<{ label: string; value: number }>;
  format: Format;
  exact?: Format;
  title: string;
  onPick?: (label: string) => void;
  highlight?: string | null;
  /** Category colour; defaults to the primary colour at varying strength. */
  color?: (label: string) => string;
}) {
  const width = 640;
  const height = 280;
  const shown = items.slice(0, 16);
  const rects = React.useMemo(() => squarify(shown, width, height), [shown]);
  const total = shown.reduce((sum, item) => sum + Math.max(0, item.value), 0);
  if (!rects.length) return <p className="py-10 text-sm text-muted-foreground">No positive values to show as shares.</p>;
  const max = Math.max(...rects.map((r) => r.value));
  return (
    <div>
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="h-[280px] w-full"
        role="img"
        aria-label={`${title}. Area shows share. ${rects.map((r) => `${r.label}: ${format(r.value)}`).join("; ")}`}
      >
        {rects.map((rect) => {
          const share = total ? (100 * rect.value) / total : 0;
          const dim = highlight && highlight !== rect.label;
          const fill = color ? color(rect.label) : "hsl(var(--primary))";
          return (
            <g
              key={rect.label}
              className={onPick ? "cursor-pointer" : undefined}
              onClick={onPick ? () => onPick(rect.label) : undefined}
              opacity={dim ? 0.35 : 1}
            >
              <rect
                x={rect.x + 1.5}
                y={rect.y + 1.5}
                width={Math.max(0, rect.w - 3)}
                height={Math.max(0, rect.h - 3)}
                rx={6}
                fill={fill}
                fillOpacity={color ? 0.32 : 0.18 + (0.6 * rect.value) / max}
                stroke={highlight === rect.label ? "hsl(var(--primary))" : "transparent"}
                strokeWidth={2}
              />
              <title>{`${rect.label}: ${exact(rect.value)} (${share.toFixed(1)}%)`}</title>
              {rect.w > 70 && rect.h > 36 ? (
                <>
                  <text x={rect.x + 10} y={rect.y + 20} className="fill-foreground text-[12px] font-semibold">
                    {rect.label.length > Math.floor(rect.w / 8) ? `${rect.label.slice(0, Math.max(3, Math.floor(rect.w / 8) - 1))}…` : rect.label}
                  </text>
                  {rect.h > 52 ? (
                    <text x={rect.x + 10} y={rect.y + 37} className="fill-muted-foreground text-[11px]">
                      {format(rect.value)} · {share.toFixed(0)}%
                    </text>
                  ) : null}
                </>
              ) : null}
            </g>
          );
        })}
      </svg>
      <p className="mt-1 text-[10px] text-muted-foreground">
        Area shows each share of the {items.length > shown.length ? `top ${shown.length}` : "displayed"} total. Hover for exact values.
      </p>
    </div>
  );
}

function pretty(key: string): string {
  return key.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}
