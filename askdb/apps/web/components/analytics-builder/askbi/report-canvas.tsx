"use client";

import { DISPLAY_CURRENCY_NOTE } from "@/lib/display-currency";

import type { BiCrossFilter, BiPanel, BiPlan, BiReportCard } from "@nql/shared-types";
import type * as React from "react";
import { ArrowUpRight, BarChart3, ChartNoAxesCombined, Filter, MapPinned, Target, Users, Wallet } from "lucide-react";
import { formatReportValue } from "./report-format";
import { ReportPanel } from "./report-panel";
import { RegionalContributions } from "./regional-contributions";
import { currentValue, isRevenueLift, liftScenario, regionalContributions, reportScopeSpec, LIFT_BASELINE_ID, LIFT_REGION_BASELINE_ID } from "./revenue-lift";
import { type PanelResult, type ReportAction } from "./use-askbi";

// Report cards come from the pack (analytics_builder.yaml `reports`); icons are by name.
const CARD_ICONS: Record<BiReportCard["icon"], typeof BarChart3> = {
  trend: ChartNoAxesCombined,
  wallet: Wallet,
  map: MapPinned,
  people: Users,
  chart: BarChart3,
  target: Target,
};

const money = (value: number) => formatReportValue(value, "currency");

export function ReportCanvas({ plan, results, selected, onSelect, onCommand, onRetry, onExample, busy, briefing, scopeLabel = "Permitted regions", question, liftPercent, onLiftPercent, cards = [], crossFilter = null, onCrossFilter }: {
  plan: BiPlan | null; results: Record<string, PanelResult>; selected: string | null;
  onSelect: (id: string) => void; onCommand: (action: ReportAction, question?: string, value?: string, target?: string) => void;
  onRetry: (id: string) => void; onExample: (question: string) => void; busy: boolean; briefing: string[]; scopeLabel?: string;
  question?: string; liftPercent: number; onLiftPercent: (value: number) => void;
  /** Report cards from the pack. */
  cards?: BiReportCard[];
  /** The value every other panel is filtered to after a click, and how to set or clear it. */
  crossFilter?: BiCrossFilter | null;
  onCrossFilter?: (panelId: string, domain: string, value: string | null) => void;
}) {
  if (!plan) return <section className="relative overflow-hidden rounded-[var(--radius-card)] border border-border/70 bg-surface-raised px-5 py-8 shadow-[var(--shadow-card)] sm:px-8 sm:py-10" aria-label="Start a report">
    <div aria-hidden="true" className="pointer-events-none absolute -right-24 -top-24 size-72 rounded-full bg-primary/10 blur-3xl" />
    <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-primary">Auto Report · AskBI</p>
    <h2 className="mt-3 max-w-2xl text-2xl font-semibold tracking-tight sm:text-3xl">Start with a business question.</h2>
    <p className="mt-2 max-w-2xl text-sm leading-relaxed text-muted-foreground">Pick a leadership report or ask your own question. Every panel uses governed measures and only the data you&apos;re permitted to see.</p>
    {cards.length ? <div className="mt-8 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">{cards.map(card => { const Icon = CARD_ICONS[card.icon] ?? BarChart3; return <button key={card.key} type="button" onClick={() => onExample(card.question)} disabled={busy} className="group flex min-h-32 flex-col rounded-[var(--radius-card)] border border-border/70 bg-background p-4 text-left shadow-[var(--shadow-card)] transition-all duration-200 hover:-translate-y-0.5 hover:border-primary/45 hover:shadow-[var(--shadow-raised)] focus-visible:outline-ring disabled:opacity-60">
      <span className="flex items-center justify-between"><span className="flex size-9 items-center justify-center rounded-xl bg-primary/10 text-primary"><Icon className="size-[18px]" /></span><ArrowUpRight className="size-4 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100" /></span>
      <span className="mt-3 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">{card.label}</span>
      <span className="mt-1 block text-sm font-semibold leading-snug">{card.title}</span>
      <span className="mt-1 block text-xs leading-relaxed text-muted-foreground">{card.description}</span>
    </button>; })}</div> : <p className="mt-6 text-sm text-muted-foreground">Ask a question in the AskBI panel to build a report.</p>}
  </section>;

  const lift = isRevenueLift(plan);
  const current = lift ? currentValue(plan, results, "leader-1") : null;
  const baseline = lift ? currentValue(plan, results, LIFT_BASELINE_ID) : null;
  const scenario = liftScenario(current, baseline, liftPercent);
  const contributions = lift ? regionalContributions(plan, results) : null;
  const metricPanels = plan.panels.filter(panel => panel.kind === "kpi");
  const chartPanels = plan.panels.filter(panel => panel.kind !== "kpi");
  const visibleCharts = chartPanels.filter(panel => !contributions || !["leader-4", LIFT_REGION_BASELINE_ID].includes(panel.id));
  const scope = reportScopeSpec(plan);
  const cross = crossFilter ?? plan.crossFilter ?? null;
  const renderPanel = (panel: BiPanel) => <div key={panel.id} id={`askbi-panel-${panel.id}`} data-askbi-pdf className={`min-w-0 scroll-mt-6 ${panel.kind === "table" && panel.spec.dimensions.length > 2 ? "md:col-span-2" : ""}`}><fieldset disabled={busy} className="h-full min-w-0"><legend className="sr-only">{panel.title} actions</legend><ReportPanel panel={panel} state={results[panel.id]} selected={selected === panel.id} onSelect={() => onSelect(panel.id)} onRetry={() => onRetry(panel.id)} onCommand={onCommand}
    highlight={cross?.panelId === panel.id ? cross.value : null}
    filteredBy={cross && cross.panelId !== panel.id && panel.spec.filters.some(f => f.domain === cross.domain) ? `${cross.label}: ${cross.value}` : null}
    onPick={onCrossFilter && !busy ? value => onCrossFilter(panel.id, panel.spec.dimensions[0] ?? "", cross?.panelId === panel.id && cross.value === value ? null : value) : undefined} /></fieldset></div>;
  return <div className="askbi-report space-y-5" aria-label="AskBI report">
    {question && <div data-askbi-pdf className="flex items-start gap-3 rounded-[var(--radius-card)] border border-border/70 bg-surface-raised px-4 py-3 text-sm shadow-[var(--shadow-card)]"><span className="mt-0.5 shrink-0 rounded-full bg-primary/10 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-primary">Your question</span><span className="leading-relaxed">{question}</span></div>}
    <header data-askbi-pdf className="relative overflow-hidden rounded-[var(--radius-card)] border border-border/70 bg-surface-raised px-5 py-5 shadow-[var(--shadow-card)] sm:px-6">
      <div aria-hidden="true" className="absolute inset-y-0 left-0 w-1 bg-gradient-to-b from-primary to-ai" />
      <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-primary">Scio · Governed report</p>
      <h2 className="mt-1.5 text-2xl font-semibold tracking-tight sm:text-[1.7rem]">{plan.title}</h2>
      <div className="mt-3 flex flex-wrap gap-1.5 text-[11px]">
        <MetaChip>{scope?.dateFrom} – {scope?.dateTo}</MetaChip>
        <MetaChip>{plan.reportFilter?.make ?? "All makes"}</MetaChip>
        {plan.reportFilter?.region ? <MetaChip>{plan.reportFilter.region}</MetaChip> : null}
        <MetaChip>{scopeLabel}</MetaChip>
        <MetaChip>{plan.panels.length} panels</MetaChip>
      </div>
      <p className="mt-3 text-[11px] text-muted-foreground">{DISPLAY_CURRENCY_NOTE}</p>
    </header>
    {cross ? <div role="status" className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-card)] border border-primary/30 bg-primary/5 px-4 py-2.5 text-sm">
      <span className="flex items-center gap-2"><Filter className="size-4 text-primary" />Other panels are filtered to <strong className="font-semibold">{cross.label}: {cross.value}</strong></span>
      {onCrossFilter ? <button type="button" disabled={busy} className="rounded-lg border border-border bg-background px-2.5 py-1 text-xs font-medium hover:bg-muted disabled:opacity-50" onClick={() => onCrossFilter(cross.panelId, cross.domain, null)}>Clear filter</button> : null}
    </div> : chartPanels.some(p => p.spec.dimensions.some(d => !["month", "quarter", "year"].includes(d))) && onCrossFilter ? <p className="text-[11px] text-muted-foreground">Tip: click a bar or tile to filter every other panel to that value.</p> : null}
    {/* Leaders read the summary first; it arrives after the panels, so it fills in above them. */}
    {briefing.length > 0 && <section data-askbi-pdf aria-label="Executive Intelligence" className="rounded-2xl border border-primary/25 bg-primary/5 p-4 sm:p-5"><h3 className="text-xs font-semibold uppercase tracking-wider text-primary">Executive Intelligence</h3>{briefing.map((paragraph, index) => <p className="mt-2 max-w-4xl text-sm leading-relaxed" key={index}>{paragraph}</p>)}</section>}
    {metricPanels.length > 0 && <section aria-label="Key metrics"><div className={`grid gap-3 ${metricPanels.length > 1 ? "sm:grid-cols-2" : ""}`}>{metricPanels.map(panel => renderPanel(panel))}</div></section>}
    {lift && <section data-askbi-pdf aria-label="Revenue lift scenario" className="rounded-2xl border border-border bg-surface-raised p-4 sm:p-5"><div className="flex flex-wrap items-start justify-between gap-3"><div><p className="text-xs font-semibold uppercase tracking-wider text-primary">Revenue lift scenario</p><h3 className="mt-1 text-lg font-semibold">Target: {liftPercent}% above prior period</h3><p className="mt-1 text-xs text-muted-foreground">A target comparison based on completed sales data, not a forecast.</p></div><label className="flex min-w-52 flex-col gap-2 text-xs font-medium">Target lift: {liftPercent}%<input type="range" min="5" max="30" step="5" value={liftPercent} onChange={event => onLiftPercent(Number(event.target.value))} className="w-52 accent-primary" aria-label="Revenue lift target percentage" /></label></div>
      {scenario ? <div className="mt-5 grid gap-4 border-t border-border pt-4 sm:grid-cols-3"><div><p className="text-xs text-muted-foreground">Actual lift vs prior</p><p className={`mt-1 text-xl font-semibold tabular-nums ${scenario.actualLift >= 0 ? "text-success" : "text-danger"}`}>{scenario.actualLift >= 0 ? "+" : ""}{scenario.actualLift.toFixed(1)}%</p></div><div><p className="text-xs text-muted-foreground">Target revenue</p><p className="mt-1 text-xl font-semibold tabular-nums">{money(scenario.target)}</p></div><div><p className="text-xs text-muted-foreground">{scenario.gap >= 0 ? "Above target" : "Shortfall to target"}</p><p className={`mt-1 text-xl font-semibold tabular-nums ${scenario.gap >= 0 ? "text-success" : "text-danger"}`}>{money(Math.abs(scenario.gap))}</p></div><div className="sm:col-span-3"><div className="h-3 overflow-hidden rounded-full bg-muted" role="img" aria-label={`Actual revenue ${money(scenario.current)}; target revenue ${money(scenario.target)}`}><div className="askbi-target-bar h-full rounded-full" style={{ width: `${Math.min(100, Math.max(0, scenario.current / scenario.target * 100))}%` }} /></div><div className="mt-2 flex justify-between text-xs text-muted-foreground"><span>Actual {money(scenario.current)}</span><span>Target {money(scenario.target)}</span></div></div></div> : <p className="mt-4 border-t border-border pt-4 text-sm text-muted-foreground">The lift comparison needs completed current and prior-period revenue, with a prior value above zero. Target variance is unavailable for this selection.</p>}
    </section>}
    {(visibleCharts.length > 0 || contributions) && <section aria-label="Report analysis"><p className="mb-3 text-xs font-semibold uppercase tracking-wider text-muted-foreground">Explore the breakdown</p><div className="askbi-chart-grid grid gap-4 md:grid-cols-2">{chartPanels.map(panel => {
      if (contributions && panel.id === LIFT_REGION_BASELINE_ID) return null;
      if (contributions && panel.id === "leader-4") return <div id="askbi-panel-leader-4" key="region-contributions" className="min-w-0"><RegionalContributions data={contributions} /></div>;
      return renderPanel(panel);
    })}</div></section>}
    {plan.assumptions.length > 0 && <p data-askbi-pdf className="border-t border-border pt-4 text-xs leading-relaxed text-muted-foreground">{plan.assumptions.join(" ")}</p>}
  </div>;
}

function MetaChip({ children }: { children: React.ReactNode }) {
  return <span className="inline-flex items-center rounded-full border border-border/70 bg-muted/40 px-2.5 py-1 font-medium text-muted-foreground">{children}</span>;
}
