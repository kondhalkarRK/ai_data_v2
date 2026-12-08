"use client";

import * as React from "react";
import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import type { AnalyticsSpec, BiPanel } from "@nql/shared-types";
import { ArrowDown, ArrowUp, Filter, MessageSquare, MoreHorizontal, Table2, Trash2 } from "lucide-react";
import { ResultChart, ChartValueFormatContext, type ChartKind } from "@/components/chat/result-chart";
import { MatrixHeatmap, Treemap, categoryColumns } from "@/components/analytics-builder/viz";
import { AnimatedNumber } from "@/components/ui/animated-number";
import { Button } from "@/components/ui/button";
import { downloadCsv } from "@/lib/analytics/helpers";
import { overlay } from "@/lib/surface";
import { cn } from "@/lib/utils";
import { formatReportValue, reportCategoryColor } from "./report-format";
import { panelScope, type PanelResult, type ReportAction } from "./use-askbi";

const TIME = new Set(["month", "quarter", "year"]);

export function ReportPanel({ panel, state, selected, onSelect, onRetry, onCommand, highlight = null, filteredBy = null, onPick }: {
  panel: BiPanel; state?: PanelResult; selected: boolean; onSelect: () => void; onRetry: () => void;
  onCommand: (action: ReportAction, question?: string, value?: string, target?: string) => void;
  /** The value this panel was clicked on (cross-filter source); others are dimmed. */
  highlight?: string | null;
  /** "Brand: Tata" when another panel's click filters this one. */
  filteredBy?: string | null;
  /** Click a category to cross-filter the other panels. */
  onPick?: (value: string) => void;
}) {
  const [table, setTable] = React.useState(false);
  const result = state?.result;
  const current = state?.scope === panelScope(panel);
  const chart = result?.chart;
  const chartKind = (["bar", "line", "area", "pie", "scatter"].includes(panel.spec.viz) ? panel.spec.viz : ["bar", "line", "area", "pie", "scatter"].includes(chart?.type ?? "") ? chart?.type : "bar") as ChartKind;
  const metric = panel.spec.metrics[0] ?? "";
  const format = (value: unknown) => formatReportValue(value, result?.meta.metricFormat);
  const exact = (value: unknown) => formatReportValue(value, result?.meta.metricFormat, false);
  const valueColumn = String(result?.meta.valueColumn ?? metric);
  const kpiValue = result?.rows[0]?.[valueColumn];
  const category = panel.spec.dimensions.find(d => !TIME.has(d));
  const pick = category && onPick ? onPick : undefined;
  const showTable = table || panel.kind === "table";
  return <article data-metric={metric} className={cn(
    "askbi-panel group/panel flex h-full min-w-0 flex-col rounded-[var(--radius-card)] border bg-surface-raised p-4 shadow-[var(--shadow-card)] transition-shadow duration-200 hover:shadow-[var(--shadow-raised)] sm:p-5",
    selected ? "border-primary ring-1 ring-primary/25" : highlight ? "border-primary/50" : "border-border/70",
  )}>
    <div className="flex items-start justify-between gap-3">
      <div className="min-w-0">
        <h3 className="text-sm font-semibold leading-snug tracking-tight">{panel.title}</h3>
        <p className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
          {panel.kind !== "kpi" ? <span>{panel.spec.dateFrom} – {panel.spec.dateTo}</span> : null}
          {filteredBy ? <span className="inline-flex items-center gap-1 rounded-full bg-primary/10 px-2 py-0.5 font-medium text-primary"><Filter className="size-3" />{filteredBy}</span> : null}
        </p>
      </div>
      <DropdownMenu.Root>
        <DropdownMenu.Trigger asChild>
          <button type="button" aria-label={`${panel.title} options`} className="shrink-0 rounded-lg border border-transparent p-1.5 text-muted-foreground transition-colors hover:border-border hover:bg-muted/60 hover:text-foreground focus-visible:outline-ring"><MoreHorizontal className="size-4" /></button>
        </DropdownMenu.Trigger>
        <DropdownMenu.Portal>
          <DropdownMenu.Content align="end" sideOffset={4} className={overlay.dropdown}>
            <DropdownMenu.Item className={cn(overlay.menuItem, "flex items-center gap-2")} onSelect={onSelect}><MessageSquare className="size-3.5" />Ask about this</DropdownMenu.Item>
            {panel.kind !== "table" ? <DropdownMenu.Item className={cn(overlay.menuItem, "flex items-center gap-2")} onSelect={() => setTable(value => !value)}><Table2 className="size-3.5" />{table ? "Show chart" : "Inspect data"}</DropdownMenu.Item> : null}
            <DropdownMenu.Separator className="my-1 h-px bg-border" />
            <DropdownMenu.Item className={cn(overlay.menuItem, "flex items-center gap-2")} onSelect={() => onCommand("move_up", "", undefined, panel.id)}><ArrowUp className="size-3.5" />Move up</DropdownMenu.Item>
            <DropdownMenu.Item className={cn(overlay.menuItem, "flex items-center gap-2")} onSelect={() => onCommand("move_down", "", undefined, panel.id)}><ArrowDown className="size-3.5" />Move down</DropdownMenu.Item>
            <DropdownMenu.Item className={cn(overlay.menuItem, "flex items-center gap-2 text-danger")} onSelect={() => onCommand("remove", "", undefined, panel.id)}><Trash2 className="size-3.5" />Remove</DropdownMenu.Item>
          </DropdownMenu.Content>
        </DropdownMenu.Portal>
      </DropdownMenu.Root>
    </div>
    <p role="status" className="mt-2 text-xs text-muted-foreground empty:hidden">{state?.loading ? result ? "Updating · previous values shown" : "" : result && !current ? "Previous selection · refresh to update" : ""}</p>
    {state?.loading && !result ? <PanelSkeleton kpi={panel.kind === "kpi"} /> : null}
    {result && !current && <p className="text-xs text-muted-foreground">Shown scope: {state?.resultSpec?.dateFrom ?? "previous"} – {state?.resultSpec?.dateTo ?? "selection"}</p>}
    {state?.error && <p role="alert" className="mt-2 text-xs text-danger">{state.error}</p>}
    {(!result || state?.error || !current) && !state?.loading && <Button size="sm" variant="secondary" className="mt-2 self-start" onClick={onRetry}>Retry</Button>}
    {result && (result.rows.length === 0 ? <p className="flex min-h-36 items-center text-sm text-muted-foreground">No data for this selection. This is not a zero value.</p>
      : panel.kind === "kpi" && !table ? <div className="mt-auto pt-5"><div title={exact(kpiValue)} data-export-value={format(kpiValue)} className="askbi-kpi-value text-3xl font-semibold tracking-tight tabular-nums sm:text-[2.4rem]">{typeof kpiValue === "number" ? <AnimatedNumber value={kpiValue} format={format} /> : format(kpiValue)}</div><p className="mt-2 text-xs text-muted-foreground">{panel.spec.dateFrom} – {panel.spec.dateTo}</p></div>
      : !showTable && panel.kind === "chart" && chart ? <PanelChart panel={panel} chart={chart} columns={result.columns} rows={result.rows} chartKind={chartKind} metricFormat={result.meta.metricFormat} format={format} exact={exact} pick={pick} highlight={highlight} />
      : <div className="mt-4 overflow-auto rounded-lg border border-border/50"><table className="w-full text-left text-xs"><caption className="sr-only">{panel.title} underlying data</caption><thead className="bg-muted/30"><tr>{result.columns.map(column => <th className="whitespace-nowrap px-2.5 py-2 font-semibold" key={column}>{column.replaceAll("_", " ")}</th>)}</tr></thead><tbody>{result.rows.map((row, index) => <tr key={index} className="odd:bg-muted/15">{result.columns.map(column => <td key={column} className="whitespace-nowrap border-t border-border/40 px-2.5 py-1.5 tabular-nums">{column === valueColumn ? exact(row[column]) : formatReportValue(row[column], undefined, false)}</td>)}</tr>)}</tbody></table></div>)}
    {pick && result?.rows.length && panel.kind === "chart" && !showTable ? <p className="mt-2 text-[10px] text-muted-foreground">{highlight ? "Click the same value again to clear the filter." : "Click a value to filter the other panels."}</p> : null}
    {result?.insights?.executive && panel.kind === "chart" && <p className="mt-3 border-t border-border/60 pt-3 text-xs leading-relaxed text-muted-foreground">{result.insights.executive}</p>}
    <details className="mt-3 border-t border-border/60 pt-3 text-xs"><summary className="cursor-pointer text-muted-foreground hover:text-foreground focus-visible:outline-ring">Data and definition</summary><div className="mt-2 space-y-2 text-muted-foreground"><p>{panel.rationale}</p><p>Data as of: {String(result?.meta.dataAsOf ?? "Unknown")}</p>{result?.meta.notes?.map((note, index) => <p key={index}>{String(note)}</p>)}{result?.meta.warnings?.map((note, index) => <p key={index}>{String(note)}</p>)}{panel.spec.dimensions.length > 0 && <label className="block">Visualization <select aria-label={`${panel.title} visualization`} className="ml-2 rounded border border-input bg-background p-1" value={panel.spec.viz} onChange={event => onCommand("visualize", "", event.target.value as AnalyticsSpec["viz"], panel.id)}>{["auto", "bar", "line", "area", "pie", "donut", "scatter", "heatmap", "treemap", "table"].map(viz => <option key={viz}>{viz}</option>)}</select></label>}{result && <><Button size="sm" variant="secondary" onClick={() => downloadCsv(`${panel.title}.csv`, result.columns, result.rows)}>Export CSV</Button><details><summary>Governed SQL</summary><pre className="mt-2 overflow-auto whitespace-pre-wrap">{result.sql}</pre></details></>}<a className="block text-primary underline" href="/data-quality">Open Data Trust</a></div></details>
  </article>;
}

function PanelChart({ panel, chart, columns, rows, chartKind, metricFormat, format, exact, pick, highlight }: {
  panel: BiPanel; chart: NonNullable<NonNullable<PanelResult["result"]>["chart"]>; columns: string[]; rows: Array<Record<string, unknown>>;
  chartKind: ChartKind; metricFormat?: string; format: (value: unknown) => string; exact: (value: unknown) => string;
  pick?: (value: string) => void; highlight: string | null;
}) {
  const single = panel.spec.dimensions.length === 1 && !TIME.has(panel.spec.dimensions[0] ?? "");
  if (panel.spec.viz === "bar" && single) return <RankedBars points={chart.points} x={chart.x} y={chart.y} format={format} exact={exact} title={panel.title} onPick={pick} highlight={highlight} />;
  if (panel.spec.viz === "treemap") {
    return <div className="mt-4"><Treemap title={panel.title} items={chart.points.map(point => ({ label: String(point[chart.x] ?? "Unknown"), value: Number(point[chart.y]) || 0 }))} format={value => format(value)} exact={value => exact(value)} onPick={pick} highlight={highlight} color={reportCategoryColor} /></div>;
  }
  if (panel.spec.viz === "heatmap") {
    const categories = categoryColumns(columns, rows, [chart.y]);
    if (categories.length >= 2) return <div className="mt-4"><MatrixHeatmap rows={rows} rowKey={categories[0]!} columnKey={categories[1]!} valueKey={chart.y} format={value => format(value)} exact={value => exact(value)} onPick={pick} highlight={highlight} /></div>;
  }
  const clickable = pick && !TIME.has(chart.x);
  return <ChartValueFormatContext.Provider value={{ compact: format, exact, currency: metricFormat === "currency", categoryColor: reportCategoryColor }}><ResultChart key={`${panel.id}-${panel.spec.viz}-${panel.daily}`} rows={chart.points} columns={columns} xKey={chart.x} yKey={chart.y} series={chart.series} initialType={chartKind} hideTypeSelect hideControls hideHeading onPointClick={clickable ? row => { const value = row[chart.x]; if (value != null && String(value)) pick(String(value)); } : undefined} /></ChartValueFormatContext.Provider>;
}

function RankedBars({ points, x, y, format, exact, title, onPick, highlight }: { points: Array<Record<string, unknown>>; x: string; y: string; format: (value: unknown) => string; exact: (value: unknown) => string; title: string; onPick?: (value: string) => void; highlight: string | null }) {
  const rows = points.map(point => ({ label: String(point[x] ?? "Unknown"), value: Number(point[y]) })).filter(point => Number.isFinite(point.value)).slice(0, 8);
  const max = Math.max(0, ...rows.map(row => Math.abs(row.value)));
  if (!rows.length) return <p className="py-10 text-sm text-muted-foreground">No chartable rows.</p>;
  const summary = `${title}. ${rows.map(row => `${row.label}: ${format(row.value)}`).join("; ")}`;
  // Clickable bars are buttons, which an image role would hide from screen readers.
  return <div className="mt-5 space-y-2.5" {...(onPick ? { role: "group", "aria-label": title } : { role: "img", "aria-label": summary })}>
    {rows.map((row, index) => {
      const dim = highlight && highlight !== row.label;
      const content = <><span className="truncate text-left text-muted-foreground" title={row.label}>{row.label}</span><div className="h-2.5 overflow-hidden rounded-full bg-muted"><div className="askbi-bar h-full rounded-full transition-[width] duration-500" style={{ width: `${max > 0 ? Math.max(2, Math.abs(row.value) / max * 100) : 0}%`, background: `linear-gradient(90deg, ${reportCategoryColor(row.label)}, ${reportCategoryColor(row.label)}aa)` }} /></div><span className="min-w-14 text-right font-medium tabular-nums">{format(row.value)}</span></>;
      const className = cn("grid w-full grid-cols-[minmax(5rem,8rem)_minmax(0,1fr)_auto] items-center gap-2 rounded-md px-1 py-0.5 text-xs transition-opacity", dim && "opacity-40", highlight === row.label && "bg-primary/10");
      return onPick
        ? <button type="button" key={`${row.label}-${index}`} title={`${row.label}: ${exact(row.value)} · click to filter other panels`} className={cn(className, "hover:bg-muted/50")} onClick={() => onPick(row.label)}>{content}</button>
        : <div title={`${row.label}: ${exact(row.value)}`} key={`${row.label}-${index}`} className={className}>{content}</div>;
    })}
  </div>;
}

function PanelSkeleton({ kpi }: { kpi: boolean }) {
  return <div className="mt-4 animate-pulse space-y-2" aria-hidden="true">
    {kpi ? <div className="h-10 w-40 rounded-lg bg-muted" /> : [80, 64, 52, 40, 30].map(width => <div key={width} className="h-3 rounded-full bg-muted" style={{ width: `${width}%` }} />)}
  </div>;
}
