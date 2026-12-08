"use client";

import type {
  AnalyticsAnalysisKind,
  AnalyticsCapabilities,
  AnalyticsCompareTo,
  AnalyticsComparison,
  AnalyticsValueFilter,
  AnalyticsFilterSpec,
  AnalyticsFix,
  AnalyticsIssue,
  AnalyticsOption,
  AnalyticsRunResponse,
  AnalyticsSpec,
  AnalyticsSuggestion,
  AnalyticsVizKind,
  SavedAnalysis,
  SemanticPackResponse,
} from "@nql/shared-types";
import {
  AlertTriangle,
  BarChart3,
  Boxes,
  Calendar,
  CheckCircle2,
  ChevronDown,
  Code2,
  Copy,
  ShieldCheck,
  Download,
  Filter,
  Gauge,
  GitCompareArrows,
  Link2,
  Redo2,
  Send,
  Undo2,
  Grid3x3,
  Info,
  Layers,
  LineChart,
  Lightbulb,
  Loader2,
  PieChart,
  Play,
  RotateCcw,
  Save,
  Search,
  SlidersHorizontal,
  Sparkles,
  Table2,
  Trash2,
  TrendingUp,
  Wand2,
} from "lucide-react";
import Link from "next/link";
import * as React from "react";

import { MatrixHeatmap, PivotTable, Treemap, categoryColumns } from "@/components/analytics-builder/viz";
import { InsightSummary } from "@/components/chat/insight-summary";
import { ResultChart, type ChartKind } from "@/components/chat/result-chart";
import type { InsightDepth, NarrationSections } from "@/components/chat/types";
import { ModulePanel } from "@/components/shell/module-chrome";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  EMPTY_SPEC,
  useAnalyticsAssist,
  useAnalyticsCapabilities,
  useAnalyticsInspect,
  useAnalyticsRun,
  useFilterValues,
  useSavedAnalysisMutations,
} from "@/hooks/use-analytics";
import {
  DATE_PRESETS,
  LIMITED_ANALYSES,
  SINGLE_METRIC_ANALYSES,
  applyFix,
  columnLabel,
  downloadCsv,
  formatCell,
  formatDateRangeLabel,
  formatQuerySentence,
  normalizeSpec,
  prettyLabel,
  recommendViz,
} from "@/lib/analytics/helpers";
import { useRegionAccess } from "@/hooks/use-session";
import { ApiError } from "@/lib/api-client";
import { cn } from "@/lib/utils";

const VIZ_OPTIONS: Array<{
  id: AnalyticsVizKind;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
}> = [
  { id: "table", label: "Table", icon: Table2 },
  { id: "bar", label: "Bar", icon: BarChart3 },
  { id: "line", label: "Line", icon: LineChart },
  { id: "area", label: "Area", icon: TrendingUp },
  { id: "pie", label: "Pie", icon: PieChart },
  { id: "kpi", label: "KPI", icon: Gauge },
  { id: "heatmap", label: "Heatmap", icon: Grid3x3 },
  { id: "treemap", label: "Treemap", icon: Boxes },
];

const COMPOSER_TABS = [
  { id: "metrics" as const, label: "Metrics", hint: "What to measure", icon: Gauge },
  { id: "dimensions" as const, label: "Dimensions", hint: "How to split it", icon: Layers },
  { id: "advanced" as const, label: "Advanced Analytics", hint: "Ranking, growth, targets", icon: SlidersHorizontal },
];

type ComposerTab = (typeof COMPOSER_TABS)[number]["id"];

const ANALYSIS_GROUP_ORDER = ["Basics", "Ranking", "Distribution", "Running", "Moving", "Growth", "Variance"];
const WINDOW_OPTIONS = [3, 6, 12];
const RANK_METHODS: Array<{ id: NonNullable<AnalyticsSpec["rankMethod"]>; label: string; hint: string }> = [
  { id: "rank", label: "Rank", hint: "Ties share a rank; the next rank is skipped (1, 1, 3)" },
  { id: "dense_rank", label: "Dense rank", hint: "Ties share a rank; no gaps (1, 1, 2)" },
  { id: "row_number", label: "Row number", hint: "Unique position for every row (1, 2, 3)" },
];

const MAX_METRICS = 3;
/**
 * Analyses whose rows are disjoint slices of the same total, so an additive metric
 * column may be summed into a Total row. Ratios, ranks, running and growth values never are.
 */
const TOTAL_ANALYSES = new Set<AnalyticsAnalysisKind>([
  "basic",
  "breakdown",
  "trend",
  "comparison",
  "top_n",
  "bottom_n",
  "contribution",
]);

/** Identity of what an analysis computes; the chart type is presentation only. */
function specKey(spec: AnalyticsSpec): string {
  return JSON.stringify({ ...spec, viz: undefined });
}

const HISTORY_LIMIT = 30;
const TIME_DIMENSIONS = new Set(["month", "quarter", "year"]);
/** Analyses the API can add previous-period values to (see runner COMPARABLE_ANALYSES). */
export const COMPARABLE_ANALYSES = new Set<AnalyticsAnalysisKind>(["basic", "breakdown", "comparison", "top_n", "bottom_n"]);
const COMPARE_OPTIONS: Array<{ id: AnalyticsCompareTo; label: string }> = [
  { id: "previous_period", label: "vs period before" },
  { id: "previous_year", label: "vs same period last year" },
];
const VALUE_OPERATORS: Array<AnalyticsValueFilter["operator"]> = [">", ">=", "<", "<="];

/** Why "Compare" can't apply to this selection, or null when it can. */
export function comparisonBlocker(spec: AnalyticsSpec, caps: AnalyticsCapabilities | undefined): string | null {
  // Growth contribution compares two periods itself; the choice sets its base period.
  if (spec.analysis === "growth_contribution") return null;
  if (!COMPARABLE_ANALYSES.has(spec.analysis)) {
    return "Comparison works with Standard, Comparison and Top/Bottom N. For trends use YoY or period growth.";
  }
  const timeDims = new Set([...TIME_DIMENSIONS, ...(caps?.dimensions ?? []).filter((d) => d.time).map((d) => d.id)]);
  if (spec.dimensions.some((d) => timeDims.has(d))) {
    return "Remove the time breakdown to compare periods; for trends use YoY or period growth.";
  }
  if (!spec.datePreset || (spec.datePreset === "custom" && !(spec.dateFrom && spec.dateTo))) {
    return "Pick a date range to compare it with an earlier one.";
  }
  return null;
}

/** The next level to drill into from the result's first category, from the pack hierarchy. */
export function drillStep(
  spec: AnalyticsSpec | null,
  caps: AnalyticsCapabilities | undefined,
): { from: string; to: string; domain: string; fromLabel: string; toLabel: string } | null {
  if (!spec || !caps) return null;
  const from = spec.dimensions.find((id) => !caps.dimensions.find((d) => d.id === id)?.time && !TIME_DIMENSIONS.has(id));
  const source = caps.dimensions.find((d) => d.id === from);
  const target = caps.dimensions.find((d) => d.id === source?.drillTo);
  if (!from || !source?.filterDomain || !target || spec.dimensions.includes(target.id)) return null;
  return { from, to: target.id, domain: source.filterDomain, fromLabel: source.label, toLabel: target.label };
}

const URL_PARAM = "analysis";

function toBase64Url(text: string): string {
  const bytes = new TextEncoder().encode(text);
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function fromBase64Url(value: string): string {
  const binary = atob(value.replace(/-/g, "+").replace(/_/g, "/"));
  return new TextDecoder().decode(Uint8Array.from(binary, (c) => c.charCodeAt(0)));
}

/** Only what differs from an empty builder, so links stay short. */
export function encodeSpec(spec: AnalyticsSpec): string {
  const compact = Object.fromEntries(
    Object.entries(spec).filter(([key, value]) => {
      const empty = (EMPTY_SPEC as unknown as Record<string, unknown>)[key];
      return JSON.stringify(value) !== JSON.stringify(empty) && value != null;
    }),
  );
  return toBase64Url(JSON.stringify(compact));
}

export function decodeSpec(value: string): Partial<AnalyticsSpec> | null {
  try {
    const parsed: unknown = JSON.parse(fromBase64Url(value));
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return null;
    const candidate = parsed as Partial<AnalyticsSpec>;
    const strings = (list: unknown) => Array.isArray(list) && list.every((item) => typeof item === "string");
    if (candidate.metrics !== undefined && !strings(candidate.metrics)) return null;
    if (candidate.dimensions !== undefined && !strings(candidate.dimensions)) return null;
    if (candidate.filters !== undefined && !Array.isArray(candidate.filters)) return null;
    return candidate;
  } catch {
    return null;
  }
}

function readSpecFromUrl(): Partial<AnalyticsSpec> | null {
  const value = new URLSearchParams(window.location.search).get(URL_PARAM);
  return value ? decodeSpec(value) : null;
}

/** Keep the current selection in the address bar so it can be shared or reopened. */
function writeSpecToUrl(spec: AnalyticsSpec | null) {
  const url = new URL(window.location.href);
  if (spec && spec.metrics.length) url.searchParams.set(URL_PARAM, encodeSpec(spec));
  else url.searchParams.delete(URL_PARAM);
  if (url.href !== window.location.href) window.history.replaceState(null, "", url);
}

/** Starter analyses come from the pack (analytics_builder.yaml), already validated by the API. */
function startersFor(caps: AnalyticsCapabilities | undefined): Array<{ label: string; description?: string; spec: AnalyticsSpec }> {
  return (caps?.starters ?? []).slice(0, 6).map((item) => ({ ...item, spec: normalizeSpec(item.spec, EMPTY_SPEC) }));
}

function capabilitiesErrorText(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 404) {
      return "The API server is running an older build without the builder endpoints. Restart the API and retry.";
    }
    if (err.isAuthError) return "Your session has expired. Sign in again and retry.";
    return `${err.message}${err.requestId ? ` (request ${err.requestId})` : ""}`;
  }
  return "The API server could not be reached. Make sure it is running on port 8000, then retry.";
}

function issuesFromError(err: unknown): { issues: AnalyticsIssue[]; suggestions: AnalyticsSuggestion[] } {
  if (!(err instanceof ApiError)) return { issues: [], suggestions: [] };
  const details = err.details ?? {};
  return {
    issues: Array.isArray(details.issues) ? (details.issues as AnalyticsIssue[]) : [],
    suggestions: Array.isArray(details.suggestions) ? (details.suggestions as AnalyticsSuggestion[]) : [],
  };
}

/** What the page around the builder can ask it to do (the Library opens analyses here). */
export interface BuilderController {
  open: (item: SavedAnalysis) => void;
}

export function AnalyticsBuilderShell({
  pack,
  onSendToReport,
  controllerRef,
}: {
  pack: SemanticPackResponse;
  /** Auto Report is available: add the saved analysis (by id) to the open report. */
  onSendToReport?: (analysisId: string) => void;
  controllerRef?: React.RefObject<BuilderController | null>;
}) {
  const regionAccess = useRegionAccess();
  // A shared link (?analysis=…) opens with its selection. The builder mounts in the browser
  // only (after the semantic pack loads), so reading the URL here is safe.
  const [sharedSpec] = React.useState<AnalyticsSpec | null>(() => {
    const shared = typeof window === "undefined" ? null : readSpecFromUrl();
    return shared ? normalizeSpec(shared, EMPTY_SPEC) : null;
  });
  const [spec, setSpec] = React.useState<AnalyticsSpec>(sharedSpec ?? EMPTY_SPEC);
  // Undo/redo of builder edits (not of runs): the selection before each change.
  const [history, setHistory] = React.useState<{ past: AnalyticsSpec[]; future: AnalyticsSpec[] }>({
    past: [],
    future: [],
  });
  const [aiPrompt, setAiPrompt] = React.useState("");
  const [sqlOpen, setSqlOpen] = React.useState(false);
  const [result, setResult] = React.useState<AnalyticsRunResponse | null>(null);
  const [previewTab, setPreviewTab] = React.useState<"chart" | "table" | "narration">("chart");
  const [error, setError] = React.useState<string | null>(null);
  const [errorSuggestions, setErrorSuggestions] = React.useState<AnalyticsSuggestion[]>([]);
  const [flash, setFlash] = React.useState<string | null>(null);
  const [activeAnalysisId, setActiveAnalysisId] = React.useState<string | null>(null);
  const [saveTitle, setSaveTitle] = React.useState("");
  const [composerTab, setComposerTab] = React.useState<ComposerTab>("metrics");
  const [showFilters, setShowFilters] = React.useState(Boolean(sharedSpec?.filters.length || sharedSpec?.valueFilter));
  const [focusDomain, setFocusDomain] = React.useState<string | null>(null);
  // The spec that produced the result on screen, so edits after a run are visibly "not run yet".
  const [resultSpec, setResultSpec] = React.useState<AnalyticsSpec | null>(null);
  // How the AI read the last "Populate builder" prompt; stays until the next prompt or Clear.
  const [aiReading, setAiReading] = React.useState<{ prompt: string; explanation: string; spec: AnalyticsSpec } | null>(null);

  const run = useAnalyticsRun();
  const assist = useAnalyticsAssist();
  const mutations = useSavedAnalysisMutations();
  const capsQuery = useAnalyticsCapabilities();
  const caps = capsQuery.data;
  const inspection = useAnalyticsInspect(spec);
  const report = inspection.data;

  const glossaryByMeasure = React.useMemo(() => {
    const map = new Map<string, string[]>();
    for (const [name, term] of Object.entries(pack.glossary.terms)) {
      if (term.mapsToMeasure) {
        const list = map.get(term.mapsToMeasure) ?? [];
        list.push(term.displayLabel ?? name, ...term.synonyms);
        map.set(term.mapsToMeasure, list);
      }
    }
    return map;
  }, [pack.glossary.terms]);

  const metricLabels = React.useMemo(
    () => Object.fromEntries((caps?.metrics ?? []).map((m) => [m.id, m.label])),
    [caps],
  );
  const dimensionLabels = React.useMemo(
    () => Object.fromEntries((caps?.dimensions ?? []).map((d) => [d.id, d.label])),
    [caps],
  );
  const datePresets = caps?.datePresets ?? DATE_PRESETS;
  const dateLabels = React.useMemo(
    () => Object.fromEntries(datePresets.map((d) => [d.id, d.label])),
    [datePresets],
  );
  const filterLabels = React.useMemo(
    () => new Map((caps?.filterDomains ?? []).map((d) => [d.id, d.label])),
    [caps],
  );
  const filterLabel = (domain: string) => filterLabels.get(domain) ?? prettyLabel(domain);
  const analysisCaps = React.useMemo(
    () => new Map((caps?.analyses ?? []).map((a) => [a.id, a])),
    [caps],
  );
  const optionMap = (items: AnalyticsOption[] | undefined) =>
    new Map((items ?? []).map((item) => [item.id, item]));
  const metricOptions = React.useMemo(() => optionMap(report?.metrics), [report]);
  const dimensionOptions = React.useMemo(() => optionMap(report?.dimensions), [report]);
  const analysisOptions = React.useMemo(() => optionMap(report?.analyses), [report]);
  const starters = React.useMemo(() => startersFor(caps), [caps]);

  const errors = (report?.issues ?? []).filter((issue) => issue.severity === "error");
  const warnings = (report?.issues ?? []).filter((issue) => issue.severity === "warning");
  const settled = !inspection.isFetching && !inspection.isPlaceholderData;
  const blocked = Boolean(report && !report.valid);

  const sentence = formatQuerySentence(spec, {
    metrics: metricLabels,
    dimensions: dimensionLabels,
    dates: dateLabels,
  });
  const dateLabel = formatDateRangeLabel(spec, dateLabels);
  const effectiveViz = result?.recommendedViz ?? recommendViz(spec);
  const singleMetric = SINGLE_METRIC_ANALYSES.has(spec.analysis);
  const stale = Boolean(result && resultSpec && specKey(resultSpec) !== specKey(spec));
  const aiEdited = Boolean(aiReading && specKey(aiReading.spec) !== specKey(spec));
  const totalColumns = React.useMemo(() => {
    if (!TOTAL_ANALYSES.has((resultSpec ?? spec).analysis)) return new Set<string>();
    const additive = new Set((caps?.metrics ?? []).filter((m) => m.additive).map((m) => m.id));
    return new Set((resultSpec ?? spec).metrics.filter((id) => additive.has(id)));
  }, [caps, resultSpec, spec]);
  const ontologyHref = spec.metrics[0]
    ? `/semantic?tab=graph&focus=${encodeURIComponent(spec.metrics[0])}`
    : "/semantic?tab=graph";
  const resultFilterDomain = React.useMemo(() => {
    const firstCategory = spec.dimensions.find((id) => !["month", "quarter", "year"].includes(id));
    return caps?.dimensions.find((d) => d.id === firstCategory)?.filterDomain ?? null;
  }, [caps, spec.dimensions]);
  // Click a bar or row: keep that value as a filter and split by the next hierarchy level.
  const drill = React.useMemo(() => drillStep(resultSpec, caps), [resultSpec, caps]);
  const compareBlocker = comparisonBlocker(spec, caps);

  function showFlash(message: string) {
    setFlash(message);
    window.setTimeout(() => setFlash(null), 2600);
  }

  /** Every builder change goes through here so it can be undone. */
  function commit(next: AnalyticsSpec) {
    if (JSON.stringify(next) === JSON.stringify(spec)) return;
    setHistory((h) => ({ past: [...h.past, spec].slice(-HISTORY_LIMIT), future: [] }));
    setSpec(next);
  }

  function undo() {
    const previous = history.past.at(-1);
    if (!previous) return;
    setHistory((h) => ({ past: h.past.slice(0, -1), future: [spec, ...h.future].slice(0, HISTORY_LIMIT) }));
    setSpec(previous);
  }

  function redo() {
    const next = history.future[0];
    if (!next) return;
    setHistory((h) => ({ past: [...h.past, spec].slice(-HISTORY_LIMIT), future: h.future.slice(1) }));
    setSpec(next);
  }

  const executeSpec = React.useCallback(
    async (next: AnalyticsSpec) => {
      setError(null);
      setErrorSuggestions([]);
      try {
        const payload = await run.mutateAsync(next);
        setResult(payload);
        setResultSpec(next);
        setPreviewTab(next.viz === "table" || payload.recommendedViz === "table" ? "table" : "chart");
        writeSpecToUrl(next);
      } catch (err) {
        setResult(null);
        setResultSpec(null);
        const { suggestions } = issuesFromError(err);
        setErrorSuggestions(suggestions);
        setError(
          err instanceof ApiError
            ? err.message
            : "Something went wrong while running the analysis. Please try again.",
        );
      }
    },
    [run],
  );

  async function handleRun() {
    await executeSpec(spec);
  }

  function update(next: AnalyticsSpec | ((prev: AnalyticsSpec) => AnalyticsSpec)) {
    setError(null);
    setErrorSuggestions([]);
    commit(typeof next === "function" ? next(spec) : next);
  }

  // Open a shared link: the selection (read into the initial state) runs once options load.
  const openedFromUrl = React.useRef(false);
  React.useEffect(() => {
    if (openedFromUrl.current || !caps || !sharedSpec?.metrics.length) return;
    const timer = window.setTimeout(() => {
      openedFromUrl.current = true;
      void executeSpec(sharedSpec);
    }, 0);
    return () => window.clearTimeout(timer);
  }, [caps, executeSpec, sharedSpec]);

  async function copyLink() {
    writeSpecToUrl(spec);
    try {
      await navigator.clipboard.writeText(window.location.href);
      showFlash("Link copied. It opens this selection for anyone with access to the data.");
    } catch {
      showFlash("Copy failed. The link is in the address bar.");
    }
  }

  async function drillInto(value: string) {
    if (!drill || !resultSpec) return;
    const next: AnalyticsSpec = {
      ...resultSpec,
      viz: spec.viz,
      dimensions: resultSpec.dimensions.map((d) => (d === drill.from ? drill.to : d)),
      filters: [
        ...resultSpec.filters.filter((f) => f.domain !== drill.domain),
        { domain: drill.domain, values: [value], operator: "=" },
      ],
    };
    commit(next);
    showFlash(`${drill.fromLabel}: ${value} → by ${drill.toLabel}. Undo goes back.`);
    await executeSpec(next);
  }

  function onResultPick(value: string) {
    if (drill) void drillInto(value);
    else void applyResultFilter(value);
  }

  function handleFix(fix: AnalyticsFix) {
    if (fix.action === "open_filters") {
      setShowFilters(true);
      setFocusDomain(fix.value ?? null);
      return;
    }
    update((prev) => applyFix(prev, fix));
    if (fix.action === "add_dimension") setComposerTab("dimensions");
    if (fix.action === "set_analysis") setComposerTab("advanced");
  }

  function applyDatePreset(preset: string) {
    update((prev) => ({
      ...prev,
      datePreset: preset || null,
      dateFrom: preset === "custom" ? prev.dateFrom : null,
      dateTo: preset === "custom" ? prev.dateTo : null,
    }));
  }

  function handleResetBuilder() {
    commit({ ...EMPTY_SPEC });
    writeSpecToUrl(null);
    setResult(null);
    setResultSpec(null);
    setAiReading(null);
    setError(null);
    setErrorSuggestions([]);
    setComposerTab("metrics");
    setShowFilters(false);
    setPreviewTab("chart");
    setActiveAnalysisId(null);
    setSaveTitle("");
    setAiPrompt("");
    showFlash("Builder cleared");
  }

  async function handleAssist() {
    if (!aiPrompt.trim()) return;
    setError(null);
    try {
      const prompt = aiPrompt.trim();
      const response = await assist.mutateAsync(prompt);
      const next = normalizeSpec({ ...response.spec, viz: "auto" }, EMPTY_SPEC);
      commit(next);
      setAiReading({ prompt, explanation: response.explanation, spec: next });
      if (next.metrics.length) await executeSpec(next);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not interpret the prompt.");
    }
  }

  function toggleMetric(id: string) {
    if (!spec.metrics.includes(id) && !singleMetric && spec.metrics.length >= MAX_METRICS) {
      showFlash(`Up to ${MAX_METRICS} metrics per analysis. Remove one to add another.`);
      return;
    }
    update((prev) => {
      const exists = prev.metrics.includes(id);
      if (exists) return { ...prev, metrics: prev.metrics.filter((m) => m !== id) };
      if (SINGLE_METRIC_ANALYSES.has(prev.analysis)) return { ...prev, metrics: [id] };
      return { ...prev, metrics: [...prev.metrics, id].slice(0, MAX_METRICS) };
    });
  }

  function toggleDimension(id: string) {
    update((prev) => {
      if (prev.dimensions.includes(id)) {
        return { ...prev, dimensions: prev.dimensions.filter((d) => d !== id) };
      }
      return applyFix(prev, { label: "", action: "add_dimension", value: id });
    });
  }

  function upsertFilter(domain: string, values: string[], operator?: string) {
    update((prev) => {
      const current = prev.filters.find((f) => f.domain === domain);
      const rest = prev.filters.filter((f) => f.domain !== domain);
      const op = operator ?? current?.operator ?? "=";
      const filters: AnalyticsFilterSpec[] =
        values.length > 0 ? [...rest, { domain, values, operator: op }] : rest;
      return { ...prev, filters };
    });
  }

  async function applyResultFilter(value: string) {
    if (!resultFilterDomain) return;
    const existing = spec.filters.find((f) => f.domain === resultFilterDomain)?.values ?? [];
    const values = existing.includes(value) ? existing : [...existing, value];
    const next: AnalyticsSpec = {
      ...spec,
      filters: [
        ...spec.filters.filter((f) => f.domain !== resultFilterDomain),
        { domain: resultFilterDomain, values, operator: "=" },
      ],
    };
    commit(next);
    await executeSpec(next);
  }

  async function applySuggestion(suggestion: AnalyticsSuggestion) {
    const next = normalizeSpec({ ...suggestion.spec, viz: "auto" }, EMPTY_SPEC);
    commit(next);
    setActiveAnalysisId(null);
    await executeSpec(next);
  }

  async function handleSave(quiet = false): Promise<string | null> {
    const title = saveTitle.trim() || result?.title || "Untitled analysis";
    try {
      if (activeAnalysisId) {
        await mutations.update.mutateAsync({ id: activeAnalysisId, title, spec, sqlSnapshot: result?.sql ?? null, viz: spec.viz });
        if (!quiet) showFlash("Analysis updated");
        return activeAnalysisId;
      }
      const created = await mutations.create.mutateAsync({ title, spec, sqlSnapshot: result?.sql ?? null, viz: spec.viz });
      setActiveAnalysisId(created.id);
      setSaveTitle(created.title);
      if (!quiet) showFlash("Analysis saved");
      return created.id;
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save analysis.");
      return null;
    }
  }

  async function sendToReport() {
    if (!onSendToReport || !result || stale) return;
    const id = await handleSave(true);
    if (id) onSendToReport(id);
  }

  async function loadSaved(item: SavedAnalysis) {
    const next = normalizeSpec(item.spec as Partial<AnalyticsSpec>, EMPTY_SPEC);
    commit(next);
    setShowFilters(Boolean(next.filters.length || next.valueFilter));
    setActiveAnalysisId(item.id);
    setSaveTitle(item.title);
    showFlash(`Loaded “${item.title}”`);
    if (next.metrics.length) await executeSpec(next);
  }

  // Kept current every render so the Library always calls the latest loadSaved.
  React.useEffect(() => {
    if (!controllerRef) return;
    controllerRef.current = { open: (item) => void loadSaved(item) };
  });

  const groupedDimensions = React.useMemo(() => {
    const groups = new Map<string, Array<{ id: string; label: string }>>();
    for (const dim of caps?.dimensions ?? []) {
      const list = groups.get(dim.group) ?? [];
      list.push({ id: dim.id, label: dim.label });
      groups.set(dim.group, list);
    }
    // Time first, then the groups in the order the pack's catalog lists them.
    const order = ["Time", ...[...groups.keys()].filter((g) => g !== "Time")];
    return order.filter((g) => groups.has(g)).map((g) => ({ group: g, items: groups.get(g) ?? [] }));
  }, [caps]);

  const groupedAnalyses = React.useMemo(() => {
    const groups = new Map<string, NonNullable<typeof caps>["analyses"]>();
    for (const item of caps?.analyses ?? []) {
      const list = groups.get(item.group) ?? [];
      list.push(item);
      groups.set(item.group, list);
    }
    return ANALYSIS_GROUP_ORDER.filter((g) => groups.has(g)).map((g) => ({ group: g, items: groups.get(g) ?? [] }));
  }, [caps]);

  const currentAnalysis = analysisCaps.get(spec.analysis);
  const runDisabled = run.isPending || spec.metrics.length === 0 || (settled && blocked);

  return (
    // Ctrl/⌘ + Enter runs from anywhere in the builder.
    <div
      className="analytics-builder relative min-h-[70vh] space-y-6"
      onKeyDown={(event: React.KeyboardEvent) => {
        if (event.key === "Enter" && (event.ctrlKey || event.metaKey) && !runDisabled) {
          event.preventDefault();
          void handleRun();
        }
      }}
    >
      {flash ? (
        <div
          role="status"
          className="fixed bottom-6 right-6 z-50 flex max-w-sm items-start gap-2 rounded-xl border border-border bg-surface-raised px-4 py-2.5 text-sm shadow-[var(--shadow-overlay)] animate-[fade-in_180ms_ease-out]"
        >
          <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-primary" />
          {flash}
        </div>
      ) : null}

      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
        <span className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-border/70 bg-surface-raised px-2.5 py-1 font-medium">
            <ShieldCheck className="size-3.5 text-success" />
            Governed metrics · read-only · your data access
          </span>
          {caps?.dataAsOf ? (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-border/70 bg-surface-raised px-2.5 py-1 font-medium">
              <span className="size-1.5 rounded-full bg-success" />
              Data through {caps.dataAsOf}
            </span>
          ) : null}
        </span>
        <Link href={ontologyHref} className="font-medium text-primary hover:underline">
          Inspect in Ontology →
        </Link>
      </div>

      <section className="relative overflow-hidden rounded-[var(--radius-card)] border border-ai/25 bg-surface-raised p-4 shadow-[var(--shadow-card)] sm:p-5">
        <div aria-hidden="true" className="pointer-events-none absolute -right-20 -top-24 size-64 rounded-full bg-ai/10 blur-3xl" />
        <div className="relative flex flex-wrap items-baseline justify-between gap-2">
          <h2 className="flex items-center gap-2 text-sm font-semibold tracking-tight">
            <span className="flex size-6 items-center justify-center rounded-lg bg-ai/15 text-ai">
              <Sparkles className="size-3.5" />
            </span>
            Describe the analysis
          </h2>
          <p className="text-[11px] text-muted-foreground">The AI fills in the builder; you review before running.</p>
        </div>
        <div className="relative mt-3 flex flex-col gap-2 sm:flex-row">
          <div className="relative flex-1">
            <Wand2 className="pointer-events-none absolute left-3.5 top-1/2 size-4 -translate-y-1/2 text-ai" />
            <Input
              value={aiPrompt}
              onChange={(event) => setAiPrompt(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter") void handleAssist();
              }}
              placeholder="Try “Top 3 models within each brand” or “Revenue trend last 12 months”"
              className="h-11 border-border/80 bg-background pl-10 pr-14 text-sm shadow-inner"
              aria-label="AI assisted builder prompt"
            />
            <kbd className="pointer-events-none absolute right-3 top-1/2 hidden -translate-y-1/2 rounded border border-border bg-muted px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground sm:block">
              Enter
            </kbd>
          </div>
          <Button
            type="button"
            variant="ai"
            className="h-11 px-5"
            disabled={assist.isPending || !aiPrompt.trim()}
            onClick={() => void handleAssist()}
          >
            {assist.isPending ? <Loader2 className="size-4 animate-spin" /> : <Sparkles className="size-4" />}
            Populate builder
          </Button>
        </div>
        {aiReading ? (
          <div className="relative mt-3 rounded-xl border border-ai/25 bg-ai/5 px-3 py-2.5 text-xs" aria-live="polite">
            <div className="flex items-start justify-between gap-3">
              <p className="font-semibold text-foreground">
                How I read “{aiReading.prompt}”
                {aiEdited ? (
                  <span className="ml-2 font-normal text-muted-foreground">· you have changed the builder since</span>
                ) : null}
              </p>
              <button
                type="button"
                className="shrink-0 text-muted-foreground hover:text-foreground"
                aria-label="Dismiss the AI reading"
                onClick={() => setAiReading(null)}
              >
                ×
              </button>
            </div>
            <p className="mt-1 leading-relaxed text-muted-foreground">{aiReading.explanation}</p>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {aiReading.spec.metrics.map((id) => (
                <SummaryChip key={`m-${id}`} label="Metric" value={metricLabels[id] ?? prettyLabel(id)} />
              ))}
              {aiReading.spec.dimensions.map((id) => (
                <SummaryChip key={`d-${id}`} label="By" value={dimensionLabels[id] ?? prettyLabel(id)} />
              ))}
              <SummaryChip
                label="Analysis"
                value={analysisCaps.get(aiReading.spec.analysis)?.label ?? prettyLabel(aiReading.spec.analysis)}
              />
              <SummaryChip label="Date" value={formatDateRangeLabel(aiReading.spec, dateLabels) || "All dates"} />
              {aiReading.spec.filters.map((f) => (
                <SummaryChip key={`f-${f.domain}`} label={filterLabel(f.domain)} value={f.values.join(", ")} />
              ))}
            </div>
          </div>
        ) : null}
      </section>

      <div className="relative grid gap-4 lg:grid-cols-[19rem_minmax(0,1fr)]">
        <aside className="space-y-2 lg:sticky lg:top-3 lg:self-start">
          <p className="px-1 text-[10px] font-semibold uppercase tracking-[0.14em] text-muted-foreground">Build your analysis</p>
          <div className="flex flex-col gap-1.5" role="tablist" aria-label="Builder sections">
            {COMPOSER_TABS.map((tab, index) => {
              const Icon = tab.icon;
              const active = composerTab === tab.id;
              const count = tab.id === "metrics" ? spec.metrics.length : tab.id === "dimensions" ? spec.dimensions.length : 0;
              const done = tab.id === "advanced" ? spec.analysis !== "basic" : count > 0;
              const summary =
                tab.id === "metrics"
                  ? spec.metrics.map((id) => metricLabels[id] ?? prettyLabel(id)).join(", ")
                  : tab.id === "dimensions"
                    ? spec.dimensions.map((id) => dimensionLabels[id] ?? prettyLabel(id)).join(", ")
                    : currentAnalysis?.label;
              return (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  className={cn(
                    "group relative flex items-center gap-3 overflow-hidden rounded-[var(--radius-card)] border px-3 py-2.5 text-left transition-all duration-200",
                    active
                      ? "border-primary/45 bg-surface-raised text-foreground shadow-[var(--shadow-raised)]"
                      : "border-border/60 bg-surface-raised/70 text-muted-foreground shadow-[var(--shadow-card)] hover:border-border hover:bg-surface-raised",
                  )}
                  onClick={() => setComposerTab(tab.id)}
                >
                  {active ? <span aria-hidden="true" className="absolute inset-y-2 left-0 w-1 rounded-r-full bg-primary" /> : null}
                  <span
                    className={cn(
                      "relative flex size-9 shrink-0 items-center justify-center rounded-xl",
                      active ? "bg-primary text-primary-foreground" : done ? "bg-primary/10 text-primary" : "bg-muted/60",
                    )}
                  >
                    <Icon className="size-4" />
                    <span className="absolute -right-1 -top-1 flex size-4 items-center justify-center rounded-full border border-surface-raised bg-foreground text-[9px] font-bold text-background">
                      {index + 1}
                    </span>
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center justify-between gap-2">
                      <span className="text-sm font-semibold text-foreground">{tab.label}</span>
                      {count ? (
                        <span className="rounded-full bg-primary/10 px-1.5 text-[10px] font-semibold tabular-nums text-primary">{count}</span>
                      ) : null}
                    </span>
                    <span className="block truncate text-[11px]">{summary || tab.hint}</span>
                  </span>
                </button>
              );
            })}
          </div>

          <ModulePanel className="!p-3">
            {!caps ? (
              <div className="flex flex-col gap-2 py-6 text-xs text-muted-foreground">
                {capsQuery.isError ? (
                  <>
                    <p className="font-medium text-foreground">Could not load the builder options.</p>
                    <p>{capabilitiesErrorText(capsQuery.error)}</p>
                    <Button
                      size="sm"
                      variant="secondary"
                      className="w-fit"
                      disabled={capsQuery.isFetching}
                      onClick={() => void capsQuery.refetch()}
                    >
                      {capsQuery.isFetching ? <Loader2 className="size-3.5 animate-spin" /> : null}
                      Retry
                    </Button>
                  </>
                ) : (
                  <p className="flex items-center gap-2">
                    <Loader2 className="size-3.5 animate-spin" /> Loading options…
                  </p>
                )}
              </div>
            ) : composerTab === "metrics" ? (
              <>
                <SelectedPills ids={spec.metrics} labels={metricLabels} onRemove={toggleMetric} />
                {singleMetric ? (
                  <p className="mb-2 text-[10px] text-muted-foreground">
                    {currentAnalysis?.label ?? "This analysis"} uses one metric; picking another replaces it.
                  </p>
                ) : spec.metrics.length >= MAX_METRICS ? (
                  <p className="mb-2 text-[10px] text-muted-foreground">
                    {MAX_METRICS} of {MAX_METRICS} metrics chosen. Remove one to add another.
                  </p>
                ) : null}
                <SearchableChips
                  items={caps.metrics.map((m) => {
                    const option = metricOptions.get(m.id);
                    const reason = !m.supported ? m.reason : option && !option.available ? option.reason : null;
                    return {
                      id: m.id,
                      label: m.label,
                      keywords: [m.description ?? "", ...(glossaryByMeasure.get(m.id) ?? [])],
                      disabled: Boolean(reason) && !spec.metrics.includes(m.id),
                      title: reason ?? m.description ?? undefined,
                    };
                  })}
                  selected={spec.metrics}
                  onToggle={toggleMetric}
                />
              </>
            ) : composerTab === "dimensions" ? (
              <>
                <SelectedPills ids={spec.dimensions} labels={dimensionLabels} onRemove={toggleDimension} />
                <GroupedChips
                  groups={groupedDimensions}
                  selected={spec.dimensions}
                  onToggle={toggleDimension}
                  reasonFor={(id) => {
                    const option = dimensionOptions.get(id);
                    return option && !option.available ? (option.reason ?? "Not available") : null;
                  }}
                />
              </>
            ) : (
              <AdvancedPanel
                spec={spec}
                groups={groupedAnalyses}
                options={analysisOptions}
                onSelect={(id) =>
                  update((prev) => ({
                    ...prev,
                    analysis: id,
                    metrics: SINGLE_METRIC_ANALYSES.has(id) ? prev.metrics.slice(0, 1) : prev.metrics,
                  }))
                }
                onChange={(patch) => update((prev) => ({ ...prev, ...patch }))}
              />
            )}
          </ModulePanel>
        </aside>

        <div className="min-w-0 space-y-4">
          <ModulePanel className="!p-3">
            <div className="flex flex-wrap items-center gap-2">
              <label className="flex min-w-[220px] flex-1 items-center gap-2 text-[11px] text-muted-foreground">
                <Calendar className="size-3.5 shrink-0" />
                <span className="sr-only">Date range</span>
                <select
                  className="h-10 w-full rounded-[var(--radius-control)] border border-border bg-background px-2 text-sm text-foreground"
                  value={spec.datePreset ?? ""}
                  onChange={(event) => applyDatePreset(event.target.value)}
                  aria-label="Date range"
                >
                  <option value="">All dates</option>
                  {datePresets.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.label}
                    </option>
                  ))}
                </select>
              </label>
              <label className="flex items-center gap-2 text-[11px] text-muted-foreground" title={compareBlocker ?? "Adds the earlier period's value and the change to every row"}>
                <GitCompareArrows className="size-3.5 shrink-0" />
                <span className="sr-only">Compare with</span>
                <select
                  className="h-10 rounded-[var(--radius-control)] border border-border bg-background px-2 text-sm text-foreground disabled:opacity-50"
                  value={compareBlocker ? "" : (spec.compareTo ?? "")}
                  disabled={Boolean(compareBlocker)}
                  onChange={(event) => update((prev) => ({ ...prev, compareTo: (event.target.value || null) as AnalyticsCompareTo | null }))}
                  aria-label="Compare with"
                >
                  <option value="">No comparison</option>
                  {COMPARE_OPTIONS.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.label}
                    </option>
                  ))}
                </select>
              </label>
              <Button type="button" variant="secondary" className="h-10" onClick={() => setShowFilters((open) => !open)}>
                <Filter className="size-3.5" />
                {showFilters
                  ? "Hide Filters"
                  : spec.filters.length + (spec.valueFilter ? 1 : 0)
                    ? `Filters (${spec.filters.length + (spec.valueFilter ? 1 : 0)})`
                    : "Show Filters"}
              </Button>
              <div className="flex items-center" role="group" aria-label="Edit history">
                <Button type="button" variant="ghost" className="h-10 px-2.5" disabled={!history.past.length} onClick={undo} title="Undo the last change" aria-label="Undo">
                  <Undo2 className="size-4" />
                </Button>
                <Button type="button" variant="ghost" className="h-10 px-2.5" disabled={!history.future.length} onClick={redo} title="Redo" aria-label="Redo">
                  <Redo2 className="size-4" />
                </Button>
              </div>
              <Button type="button" variant="ghost" className="h-10" onClick={handleResetBuilder}>
                <RotateCcw className="size-3.5" />
                Clear
              </Button>
            </div>
            {spec.compareTo && compareBlocker ? (
              <p className="mt-2 text-[11px] text-muted-foreground">Comparison is off for this selection: {compareBlocker}</p>
            ) : null}
            {spec.datePreset && spec.datePreset !== "custom" && caps?.dataAsOf ? (
              <p className="mt-2 text-[11px] text-muted-foreground">
                Relative ranges count back from the latest loaded data ({caps.dataAsOf}), not today.
              </p>
            ) : null}

            {spec.datePreset === "custom" ? (
              <div className="mt-3 grid gap-3 sm:grid-cols-2">
                <label className="text-[11px] text-muted-foreground">
                  Start date
                  <Input
                    type="date"
                    className="mt-1 h-10"
                    max={caps?.dataAsOf ?? undefined}
                    value={spec.dateFrom ?? ""}
                    onChange={(event) => update((prev) => ({ ...prev, dateFrom: event.target.value || null }))}
                  />
                </label>
                <label className="text-[11px] text-muted-foreground">
                  End date
                  <Input
                    type="date"
                    className="mt-1 h-10"
                    min={spec.dateFrom ?? undefined}
                    value={spec.dateTo ?? ""}
                    onChange={(event) => update((prev) => ({ ...prev, dateTo: event.target.value || null }))}
                  />
                </label>
              </div>
            ) : null}

            {showFilters ? (
              <div className="mt-3 border-t border-border/50 pt-3">
                <FilterBuilder
                  key={focusDomain ?? "filters"}
                  domains={(caps?.filterDomains ?? []).filter(
                    (domain) =>
                      !regionAccess.hideRegionFilter ||
                      !["region", "city", "state"].includes(domain.id.toLowerCase()),
                  )}
                  filters={spec.filters}
                  focusDomain={focusDomain}
                  onChange={upsertFilter}
                />
                <ValueFilterRow
                  // Reset the draft when the applied threshold changes (undo, load, clear).
                  key={JSON.stringify(spec.valueFilter ?? null)}
                  metricLabel={spec.metrics[0] ? (metricLabels[spec.metrics[0]] ?? prettyLabel(spec.metrics[0])) : null}
                  metricFormat={caps?.metrics.find((m) => m.id === spec.metrics[0])?.format}
                  hasBreakdown={spec.dimensions.length > 0}
                  value={spec.valueFilter ?? null}
                  onChange={(valueFilter) => update((prev) => ({ ...prev, valueFilter }))}
                />
              </div>
            ) : null}
          </ModulePanel>

          {errors.length || warnings.length ? (
            <IssuesPanel errors={errors} warnings={warnings} onFix={handleFix} />
          ) : null}

          <section
            aria-label="Query summary"
            className="relative flex flex-col gap-3 overflow-hidden rounded-[var(--radius-card)] border border-border/70 bg-surface-raised p-4 shadow-[var(--shadow-card)] md:flex-row md:items-center md:justify-between"
          >
            <div aria-hidden="true" className="absolute inset-y-0 left-0 w-1 bg-gradient-to-b from-primary to-info" />
            <div className="min-w-0 flex-1 pl-1">
              <p className="text-[10px] font-semibold uppercase tracking-[0.14em] text-muted-foreground">You&apos;re asking for</p>
              <p className="mt-1 text-[15px] font-semibold leading-snug tracking-tight">{sentence}</p>
              <div className="mt-2 flex flex-wrap gap-1.5 text-[11px]">
                <SummaryChip label="Analysis" value={currentAnalysis?.label ?? prettyLabel(spec.analysis)} />
                <SummaryChip label="Date" value={dateLabel || "All dates"} />
                <SummaryChip
                  label="Filters"
                  value={
                    [
                      ...spec.filters.map(
                        (item) => `${filterLabel(item.domain)}${isExcluded(item.operator) ? " is not" : ":"} ${item.values.join(", ")}`,
                      ),
                      ...(spec.valueFilter && spec.metrics[0]
                        ? [`${metricLabels[spec.metrics[0]] ?? prettyLabel(spec.metrics[0])} ${spec.valueFilter.operator} ${spec.valueFilter.value.toLocaleString("en-IN")}`]
                        : []),
                    ].join(" · ") || "None"
                  }
                />
              </div>
            </div>
            <div className="flex shrink-0 flex-col items-stretch gap-1">
              <Button
                type="button"
                className="h-12 px-6 text-sm shadow-[var(--shadow-raised)]"
                disabled={runDisabled}
                title={blocked ? errors[0]?.message : "Run (Ctrl/⌘ + Enter)"}
                onClick={() => void handleRun()}
              >
                {run.isPending ? <Loader2 className="size-4 animate-spin" /> : <Play className="size-4" />}
                {stale ? "Run again" : "Run analysis"}
              </Button>
              <span className="text-center text-[10px] text-muted-foreground">
                {settled && blocked ? "Fix the highlighted issue to run" : "Ctrl/⌘ + Enter"}
              </span>
            </div>
          </section>

          {report?.suggestions.length && spec.metrics.length ? (
            <SuggestionStrip suggestions={report.suggestions} onPick={(s) => void applySuggestion(s)} />
          ) : null}

          <main className="space-y-3">
            <div className="rounded-[var(--radius-card)] border border-border/70 bg-surface-raised p-4 shadow-[var(--shadow-card)] sm:p-5">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="text-[10px] font-semibold uppercase tracking-[0.14em] text-primary">{result ? "Result" : "Preview"}</p>
                  <h3 className="mt-0.5 text-lg font-semibold tracking-tight">{result?.title ?? "Your analysis appears here"}</h3>
                  {result ? (
                    <ResultMetaLine result={result} />
                  ) : (
                    <p className="mt-1 text-xs text-muted-foreground">Configure the analysis and run it, or pick a starter.</p>
                  )}
                </div>
                <AnalysisActions
                  result={result}
                  saveTitle={saveTitle}
                  onSaveTitle={setSaveTitle}
                  onSave={() => void handleSave()}
                  onDuplicate={() => {
                    if (!activeAnalysisId) {
                      showFlash("Save the analysis first");
                      return;
                    }
                    void mutations.duplicate.mutateAsync(activeAnalysisId).then((row) => {
                      setActiveAnalysisId(row.id);
                      setSaveTitle(row.title);
                      showFlash("Duplicated");
                    });
                  }}
                  onCopyLink={spec.metrics.length ? () => void copyLink() : undefined}
                  onSendToReport={onSendToReport ? () => void sendToReport() : undefined}
                  sendBlocker={!result ? "Run the analysis first" : stale ? "Run the analysis to update it first" : null}
                  canDelete={Boolean(activeAnalysisId)}
                  deleteName={saveTitle || result?.title || "this analysis"}
                  onDelete={() => {
                    if (!activeAnalysisId) return;
                    void mutations.remove
                      .mutateAsync(activeAnalysisId)
                      .then(() => {
                        setActiveAnalysisId(null);
                        setSaveTitle("");
                        showFlash("Deleted");
                      })
                      .catch((err: unknown) =>
                        setError(err instanceof ApiError ? err.message : "Could not delete the analysis."),
                      );
                  }}
                  onExportCsv={() => {
                    if (!result?.rows.length) {
                      showFlash("Nothing to export");
                      return;
                    }
                    downloadCsv(`analysis-${Date.now()}.csv`, result.columns, result.rows);
                    showFlash("CSV downloaded");
                  }}
                  saving={mutations.create.isPending || mutations.update.isPending}
                />
              </div>

              {spec.filters.length ? (
                <div className="mt-3 flex flex-wrap items-center gap-1.5">
                  <span className="text-[11px] text-muted-foreground">Filtered to</span>
                  {spec.filters.flatMap((filt) =>
                    filt.values.map((value) => (
                      <button
                        key={`${filt.domain}-${value}`}
                        type="button"
                        title="Remove this filter"
                        className="rounded-full border border-primary/25 bg-primary/10 px-2.5 py-0.5 text-[11px] font-medium text-foreground transition-colors hover:border-primary/50 hover:bg-primary/15"
                        onClick={() => upsertFilter(filt.domain, filt.values.filter((entry) => entry !== value))}
                      >
                        {filterLabel(filt.domain)}
                        {isExcluded(filt.operator) ? " is not " : ": "}
                        {value} ×
                      </button>
                    )),
                  )}
                </div>
              ) : null}

              {error ? (
                <div className="mt-4 rounded-xl border border-orange/40 bg-orange/10 px-3 py-2.5 text-sm">
                  <p className="flex items-start gap-2">
                    <AlertTriangle className="mt-0.5 size-4 shrink-0 text-orange" />
                    <span>{error}</span>
                  </p>
                  {errorSuggestions.length ? (
                    <div className="mt-2 flex flex-wrap gap-1.5 pl-6">
                      {errorSuggestions.map((s) => (
                        <Button key={s.label} type="button" size="sm" variant="secondary" onClick={() => void applySuggestion(s)}>
                          {s.label}
                        </Button>
                      ))}
                    </div>
                  ) : null}
                </div>
              ) : null}

              {stale && !run.isPending ? (
                <div
                  role="status"
                  className="mt-4 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-warning/40 bg-warning/10 px-3 py-2 text-xs"
                >
                  <span className="flex items-center gap-2">
                    <AlertTriangle className="size-3.5 shrink-0 text-warning" />
                    This result is from your previous selection. Run the analysis to update it.
                  </span>
                  <Button type="button" size="sm" className="h-7" disabled={runDisabled} onClick={() => void handleRun()}>
                    <Play className="size-3" />
                    Run now
                  </Button>
                </div>
              ) : null}

              <div className={cn("mt-4 min-h-[320px] w-full transition-opacity", stale && "opacity-60")}>
                {result || run.isPending ? (
                  <div
                    className="mb-3 flex w-full gap-1 overflow-x-auto rounded-xl border border-border/60 bg-muted/25 p-1"
                    role="toolbar"
                    aria-label="Visualization"
                  >
                    {VIZ_OPTIONS.map((item) => {
                      const Icon = item.icon;
                      const active =
                        previewTab !== "narration" &&
                        (spec.viz === item.id || (spec.viz === "auto" && effectiveViz === item.id));
                      return (
                        <button
                          key={item.id}
                          type="button"
                          aria-pressed={active}
                          className={cn(
                            "inline-flex shrink-0 items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-[11px] font-medium transition-colors",
                            active ? "bg-background text-foreground shadow-sm ring-1 ring-border/60" : "text-muted-foreground hover:bg-background/60 hover:text-foreground",
                          )}
                          onClick={() => {
                            setSpec((prev) => ({ ...prev, viz: item.id }));
                            setPreviewTab(item.id === "table" ? "table" : "chart");
                          }}
                        >
                          <Icon className="size-3.5" />
                          {item.label}
                        </button>
                      );
                    })}
                    <button
                      type="button"
                      className={cn(
                        "ml-auto inline-flex shrink-0 items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-[11px] font-medium",
                        previewTab === "narration" ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:bg-background/60",
                      )}
                      onClick={() => setPreviewTab("narration")}
                    >
                      <Lightbulb className="size-3.5" />
                      Insight
                    </button>
                  </div>
                ) : null}
                {!result && !run.isPending ? (
                  <EmptyPreview starters={starters} onPick={(item) => void applySuggestion({ ...item, description: "" })} />
                ) : run.isPending ? (
                  <ResultSkeleton />
                ) : result ? (
                  <ResultPreview
                    result={result}
                    viz={spec.viz === "auto" ? effectiveViz : spec.viz}
                    tab={previewTab}
                    filterLabel={drill ? drill.fromLabel : resultFilterDomain ? filterLabel(resultFilterDomain) : null}
                    onFilterValue={drill || resultFilterDomain ? onResultPick : undefined}
                    pickHint={
                      drill
                        ? `Click a ${drill.fromLabel.toLowerCase()} to see it by ${drill.toLabel.toLowerCase()}. Undo goes back.`
                        : resultFilterDomain
                          ? `Click a ${filterLabel(resultFilterDomain).toLowerCase()} to focus on it and re-run.`
                          : undefined
                    }
                    totalColumns={totalColumns}
                  />
                ) : null}
              </div>
            </div>

            <div className="overflow-hidden rounded-[var(--radius-card)] border border-border/70 bg-surface-raised shadow-[var(--shadow-card)]">
              <button
                type="button"
                aria-expanded={sqlOpen}
                className="flex w-full items-center justify-between gap-3 px-4 py-3 text-left text-sm font-medium hover:bg-muted/30"
                onClick={() => setSqlOpen((value) => !value)}
              >
                <span className="flex items-center gap-2">
                  <Code2 className="size-4 text-muted-foreground" />
                  Governed SQL
                  <span className="text-[11px] font-normal text-muted-foreground">read-only, generated from the semantic layer</span>
                </span>
                <ChevronDown className={cn("size-4 text-muted-foreground transition-transform", sqlOpen && "rotate-180")} />
              </button>
              {sqlOpen ? (
                <div className="relative border-t border-border/50 bg-surface-sunken/50">
                  {result?.sql ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      className="absolute right-2 top-2 h-7 text-[11px]"
                      onClick={() => {
                        void navigator.clipboard.writeText(result.sql).then(
                          () => showFlash("SQL copied"),
                          () => showFlash("Copy failed"),
                        );
                      }}
                    >
                      <Copy className="size-3.5" />
                      Copy
                    </Button>
                  ) : null}
                  <pre className="max-h-80 overflow-auto px-4 py-3 pr-20 font-mono text-[11px] leading-relaxed text-muted-foreground">
                    {result?.sql ?? "Run an analysis to inspect the generated SQL."}
                  </pre>
                </div>
              ) : null}
            </div>

          </main>
        </div>
      </div>
    </div>
  );
}

function ResultMetaLine({ result }: { result: AnalyticsRunResponse }) {
  const meta = result.meta ?? {};
  const comparison = meta.comparison as AnalyticsComparison | null | undefined;
  const parts = [
    `${result.rows.length.toLocaleString("en-IN")}${meta.truncated ? "+" : ""} rows`,
    meta.dateLabel ? String(meta.dateLabel) : null,
    comparison ? `vs ${comparison.label}` : null,
    meta.dataAsOf ? `Data through ${String(meta.dataAsOf)}` : null,
  ].filter((part): part is string => Boolean(part));
  return (
    <div className="mt-1.5 flex flex-wrap gap-1.5">
      {parts.map((part) => (
        <span key={part} className="inline-flex items-center rounded-full border border-border/70 bg-muted/40 px-2 py-0.5 text-[11px] font-medium text-muted-foreground">
          {part}
        </span>
      ))}
    </div>
  );
}

function ResultSkeleton() {
  return (
    <div role="status" aria-label="Running the analysis" className="flex h-[320px] flex-col justify-end gap-3 rounded-xl border border-border/50 p-5">
      <div className="flex flex-1 items-end gap-3">
        {[62, 88, 45, 72, 54, 95, 38, 66].map((height, index) => (
          <div key={index} className="flex-1 animate-pulse rounded-t-md bg-muted" style={{ height: `${height}%`, animationDelay: `${index * 80}ms` }} />
        ))}
      </div>
      <p className="flex items-center gap-2 text-xs text-muted-foreground">
        <Loader2 className="size-3.5 animate-spin" />
        Compiling governed SQL and running…
      </p>
    </div>
  );
}

function IssuesPanel({
  errors,
  warnings,
  onFix,
}: {
  errors: AnalyticsIssue[];
  warnings: AnalyticsIssue[];
  onFix: (fix: AnalyticsFix) => void;
}) {
  return (
    <section className="space-y-2" aria-live="polite">
      {[...errors, ...warnings].map((issue) => {
        const isError = issue.severity === "error";
        return (
          <div
            key={`${issue.code}-${issue.message}`}
            className={cn(
              "rounded-2xl border px-3 py-2.5 text-sm",
              isError ? "border-orange/40 bg-orange/10" : "border-border/60 bg-muted/30",
            )}
          >
            <p className="flex items-start gap-2">
              {isError ? (
                <AlertTriangle className="mt-0.5 size-4 shrink-0 text-orange" />
              ) : (
                <Info className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
              )}
              <span>{issue.message}</span>
            </p>
            {issue.fixes.length ? (
              <div className="mt-2 flex flex-wrap gap-1.5 pl-6">
                {issue.fixes.map((fix) => (
                  <Button
                    key={`${fix.action}-${fix.value ?? ""}`}
                    type="button"
                    size="sm"
                    variant="secondary"
                    className="h-7 text-[11px]"
                    onClick={() => onFix(fix)}
                  >
                    <Wand2 className="size-3" />
                    {fix.label}
                  </Button>
                ))}
              </div>
            ) : null}
          </div>
        );
      })}
    </section>
  );
}

function SuggestionStrip({
  suggestions,
  onPick,
}: {
  suggestions: AnalyticsSuggestion[];
  onPick: (suggestion: AnalyticsSuggestion) => void;
}) {
  return (
    <section className="rounded-[var(--radius-card)] border border-border/60 bg-surface-raised px-3 py-2.5">
      <p className="mb-2 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
        <Lightbulb className="size-3.5 text-info" />
        Suggested analyses
      </p>
      <div className="flex flex-wrap gap-1.5">
        {suggestions.map((s) => (
          <button
            key={s.label}
            type="button"
            title={s.description}
            className="rounded-full border border-border/60 bg-background/60 px-2.5 py-1 text-[11px] font-medium hover:border-info/40 hover:bg-info/10"
            onClick={() => onPick(s)}
          >
            {s.label}
          </button>
        ))}
      </div>
    </section>
  );
}

function AdvancedPanel({
  spec,
  groups,
  options,
  onSelect,
  onChange,
}: {
  spec: AnalyticsSpec;
  groups: Array<{ group: string; items: AnalyticsCapabilities["analyses"] }>;
  options: Map<string, AnalyticsOption>;
  onSelect: (id: AnalyticsAnalysisKind) => void;
  onChange: (patch: Partial<AnalyticsSpec>) => void;
}) {
  const current = groups.flatMap((g) => g.items).find((item) => item.id === spec.analysis);
  return (
    <div className="space-y-3">
      <div className="max-h-[22rem] space-y-2.5 overflow-y-auto pr-1">
        {groups.map(({ group, items }) => (
          <div key={group}>
            <p className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">{group}</p>
            <div className="flex flex-wrap gap-1.5">
              {items.map((item) => {
                const option = options.get(item.id);
                const unavailable = option ? !option.available : false;
                const active = spec.analysis === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    aria-disabled={unavailable}
                    title={unavailable ? (option?.reason ?? undefined) : item.description}
                    className={cn(
                      "rounded-full border px-2.5 py-1 text-[11px] font-medium transition-colors",
                      active
                        ? "border-info/40 bg-info/15 text-foreground"
                        : "border-transparent bg-muted/40 text-muted-foreground hover:bg-muted",
                      unavailable && !active && "border-dashed border-border/70 bg-transparent opacity-55",
                    )}
                    onClick={() => onSelect(item.id)}
                  >
                    {item.label}
                  </button>
                );
              })}
            </div>
          </div>
        ))}
      </div>
      {current ? (
        <div className="rounded-xl bg-muted/30 px-2.5 py-2 text-[11px]">
          <p className="text-foreground">{current.description}</p>
          <p className="mt-0.5 text-muted-foreground">Needs: {current.requirement}</p>
        </div>
      ) : null}
      {spec.analysis === "moving_average" ? (
        <OptionRow label="Window">
          {WINDOW_OPTIONS.map((size) => (
            <Pill key={size} active={(spec.window ?? 3) === size} onClick={() => onChange({ window: size })}>
              {size} periods
            </Pill>
          ))}
        </OptionRow>
      ) : null}
      {spec.analysis === "ranking" ? (
        <OptionRow label="Method">
          {RANK_METHODS.map((method) => (
            <Pill key={method.id} active={(spec.rankMethod ?? "rank") === method.id} title={method.hint} onClick={() => onChange({ rankMethod: method.id })}>
              {method.label}
            </Pill>
          ))}
        </OptionRow>
      ) : null}
      {LIMITED_ANALYSES.has(spec.analysis) ? (
        <div className="flex items-center gap-2">
          <label className="text-[11px] text-muted-foreground" htmlFor="limit">
            {spec.analysis === "top_n_per_group" ? "Top per group" : "Show top"}
          </label>
          <Input
            id="limit"
            type="number"
            min={1}
            max={500}
            value={spec.limit}
            onChange={(event) => onChange({ limit: Math.min(500, Math.max(1, Number(event.target.value) || 10)) })}
            className="h-8 w-20 text-xs"
          />
        </div>
      ) : null}
    </div>
  );
}

function OptionRow({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <p className="mb-1 text-[11px] text-muted-foreground">{label}</p>
      <div className="flex flex-wrap gap-1.5">{children}</div>
    </div>
  );
}

function Pill({
  active,
  onClick,
  title,
  children,
}: {
  active: boolean;
  onClick: () => void;
  title?: string;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      title={title}
      className={cn(
        "rounded-full border px-2.5 py-1 text-[11px] font-medium",
        active ? "border-info/40 bg-info/15 text-foreground" : "border-border/50 bg-background/50 text-muted-foreground hover:bg-muted/50",
      )}
      onClick={onClick}
    >
      {children}
    </button>
  );
}

function SummaryChip({ label, value }: { label: string; value: string }) {
  return (
    <span className="inline-flex max-w-full items-center gap-1 rounded-full border border-border/60 bg-muted/30 px-2.5 py-1">
      <span className="font-semibold text-muted-foreground">{label}:</span>
      <span className="truncate text-foreground">{value}</span>
    </span>
  );
}

function SelectedPills({
  ids,
  labels,
  onRemove,
}: {
  ids: string[];
  labels: Record<string, string>;
  onRemove: (id: string) => void;
}) {
  if (!ids.length) return null;
  return (
    <div className="mb-2 flex flex-wrap gap-1">
      {ids.map((id) => (
        <button
          key={id}
          type="button"
          className="rounded-full border border-success/40 bg-success/15 px-2 py-0.5 text-[10px] font-medium"
          onClick={() => onRemove(id)}
        >
          {labels[id] ?? prettyLabel(id)} ×
        </button>
      ))}
    </div>
  );
}

function SearchableChips({
  items,
  selected,
  onToggle,
}: {
  items: Array<{ id: string; label: string; keywords?: string[]; disabled?: boolean; title?: string }>;
  selected: string[];
  onToggle: (id: string) => void;
}) {
  const [q, setQ] = React.useState("");
  const filtered = items.filter((item) => {
    const needle = q.trim().toLowerCase();
    if (!needle) return true;
    return [item.id, item.label, ...(item.keywords ?? [])].join(" ").toLowerCase().includes(needle);
  });
  return (
    <div>
      <div className="relative mb-2">
        <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
        <Input value={q} onChange={(event) => setQ(event.target.value)} placeholder="Search metrics…" className="h-8 pl-8 text-xs" />
      </div>
      <div className="flex max-h-52 flex-wrap gap-1.5 overflow-y-auto">
        {filtered.map((item) => {
          const active = selected.includes(item.id);
          return (
            <button
              key={item.id}
              type="button"
              title={item.title}
              disabled={item.disabled}
              className={cn(
                "rounded-full border px-2.5 py-1 text-[11px] font-medium transition-colors",
                active
                  ? "border-success/40 bg-success/15 text-foreground"
                  : "border-border/50 bg-background/50 text-muted-foreground hover:bg-muted/50",
                item.disabled && "cursor-not-allowed border-dashed opacity-45",
              )}
              onClick={() => onToggle(item.id)}
            >
              {item.label}
            </button>
          );
        })}
        {!filtered.length ? <p className="text-[11px] text-muted-foreground">No matches.</p> : null}
      </div>
      <p className="mt-2 text-[10px] text-muted-foreground">Dimmed options don&apos;t fit the current selection; hover to see why.</p>
    </div>
  );
}

function GroupedChips({
  groups,
  selected,
  onToggle,
  reasonFor,
}: {
  groups: Array<{ group: string; items: Array<{ id: string; label: string }> }>;
  selected: string[];
  onToggle: (id: string) => void;
  reasonFor: (id: string) => string | null;
}) {
  const [q, setQ] = React.useState("");
  return (
    <div>
      <div className="relative mb-2">
        <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
        <Input value={q} onChange={(event) => setQ(event.target.value)} placeholder="Search dimensions…" className="h-8 pl-8 text-xs" />
      </div>
      <div className="max-h-64 space-y-2 overflow-y-auto">
        {groups.map(({ group, items }) => {
          const needle = q.trim().toLowerCase();
          const visible = items.filter((item) => !needle || `${item.id} ${item.label} ${group}`.toLowerCase().includes(needle));
          if (!visible.length) return null;
          return (
            <div key={group}>
              <p className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">{group}</p>
              <div className="flex flex-wrap gap-1.5">
                {visible.map((item) => {
                  const active = selected.includes(item.id);
                  const reason = reasonFor(item.id);
                  const disabled = Boolean(reason) && !active;
                  return (
                    <button
                      key={item.id}
                      type="button"
                      disabled={disabled}
                      title={reason ?? undefined}
                      className={cn(
                        "rounded-full border px-2.5 py-1 text-[11px] font-medium",
                        active
                          ? "border-success/40 bg-success/15 text-foreground"
                          : "border-border/50 bg-background/50 text-muted-foreground hover:bg-muted/50",
                        disabled && "cursor-not-allowed border-dashed opacity-45",
                      )}
                      onClick={() => onToggle(item.id)}
                    >
                      {item.label}
                    </button>
                  );
                })}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function FilterBuilder({
  domains,
  filters,
  focusDomain,
  onChange,
}: {
  domains: Array<{ id: string; label: string }>;
  filters: AnalyticsFilterSpec[];
  focusDomain: string | null;
  onChange: (domain: string, values: string[], operator?: string) => void;
}) {
  const [draftDomain, setDraftDomain] = React.useState(focusDomain ?? "");
  const extra =
    draftDomain && !filters.some((item) => item.domain === draftDomain)
      ? [{ domain: draftDomain, values: [] as string[] }]
      : [];
  const rows = [...filters, ...extra];
  const labelFor = (id: string) => domains.find((d) => d.id === id)?.label ?? prettyLabel(id);

  function setRowDomain(previous: string, next: string) {
    if (previous && previous !== next) onChange(previous, []);
    setDraftDomain(next);
    if (next) onChange(next, filters.find((item) => item.domain === next)?.values ?? []);
  }

  return (
    <div className="space-y-3">
      {(rows.length ? rows : [{ domain: "", values: [] }]).map((row, index) => (
        <FilterRow
          key={`${row.domain || "new"}-${index}`}
          domains={domains}
          domain={row.domain}
          domainLabel={row.domain ? labelFor(row.domain) : ""}
          selected={row.values}
          filters={filters}
          excluded={isExcluded(filters.find((f) => f.domain === row.domain)?.operator)}
          onExcludedChange={(exclude) => {
            if (row.domain && row.values.length) onChange(row.domain, row.values, exclude ? "!=" : "=");
          }}
          onDomainChange={(next) => setRowDomain(row.domain, next)}
          onValuesChange={(values) => {
            if (row.domain) onChange(row.domain, values);
          }}
          onRemove={
            row.domain
              ? () => {
                  onChange(row.domain, []);
                  if (draftDomain === row.domain) setDraftDomain("");
                }
              : undefined
          }
        />
      ))}
      <Button
        type="button"
        size="sm"
        variant="secondary"
        onClick={() => {
          const unused = domains.find((item) => !filters.some((filt) => filt.domain === item.id));
          if (unused) setDraftDomain(unused.id);
        }}
      >
        Add filter
      </Button>
    </div>
  );
}

function FilterRow({
  domains,
  domain,
  domainLabel,
  selected,
  filters,
  excluded,
  onExcludedChange,
  onDomainChange,
  onValuesChange,
  onRemove,
}: {
  domains: Array<{ id: string; label: string }>;
  domain: string;
  domainLabel: string;
  selected: string[];
  filters: AnalyticsFilterSpec[];
  excluded: boolean;
  onExcludedChange: (exclude: boolean) => void;
  onDomainChange: (domain: string) => void;
  onValuesChange: (values: string[]) => void;
  onRemove?: () => void;
}) {
  const [fieldQuery, setFieldQuery] = React.useState("");
  const [valueQuery, setValueQuery] = React.useState("");
  const parentRegion = filters.find((f) => f.domain.toLowerCase() === "region");
  const isCity = domain.toLowerCase() === "city";
  const valuesQuery = useFilterValues(domain || null, {
    q: valueQuery || undefined,
    parentDomain: isCity && parentRegion?.values.length ? parentRegion.domain : undefined,
    parentValues: isCity ? parentRegion?.values : undefined,
  });
  const options = valuesQuery.data?.values ?? [];
  const fieldOptions = domains.filter((item) => {
    const needle = fieldQuery.trim().toLowerCase();
    return !needle || `${item.id} ${item.label}`.toLowerCase().includes(needle);
  });

  return (
    <div className="grid gap-2 md:grid-cols-[minmax(0,1fr)_auto_minmax(0,1.4fr)_auto]">
      <SearchableMenu
        label="Filter field"
        placeholder="Search fields…"
        display={domain ? domainLabel : "Select field"}
        query={fieldQuery}
        onQuery={setFieldQuery}
      >
        {fieldOptions.map((item) => (
          <button
            key={item.id}
            type="button"
            className={cn("flex w-full px-3 py-1.5 text-left text-sm hover:bg-muted/60", domain === item.id && "bg-info/10 font-medium")}
            onClick={() => {
              onDomainChange(item.id);
              setFieldQuery("");
            }}
          >
            {item.label}
          </button>
        ))}
      </SearchableMenu>
      <label className="text-[11px] text-muted-foreground">
        <span className="mb-1 block">Match</span>
        <select
          className="h-10 rounded-[var(--radius-control)] border border-border bg-background px-2 text-sm text-foreground disabled:opacity-50"
          value={excluded ? "exclude" : "include"}
          disabled={!domain || !selected.length}
          title={!selected.length ? "Pick values first" : undefined}
          onChange={(event) => onExcludedChange(event.target.value === "exclude")}
          aria-label={`${domainLabel || "Filter"} match`}
        >
          <option value="include">is</option>
          <option value="exclude">is not</option>
        </select>
      </label>
      <SearchableMenu
        label="Values"
        placeholder={domain ? `Search ${domainLabel}…` : "Select a field first"}
        display={
          selected.length
            ? selected.slice(0, 3).join(", ") + (selected.length > 3 ? ` +${selected.length - 3}` : "")
            : domain
              ? "Select values"
              : "—"
        }
        query={valueQuery}
        onQuery={setValueQuery}
        disabled={!domain}
      >
        {valuesQuery.isPending && domain ? (
          <p className="px-3 py-2 text-[11px] text-muted-foreground">Loading values…</p>
        ) : null}
        {valuesQuery.isError ? (
          <p className="px-3 py-2 text-[11px] text-muted-foreground">Values couldn&apos;t be loaded. Try again shortly.</p>
        ) : null}
        {options.map((item) => {
          const active = selected.includes(item.value);
          return (
            <button
              key={item.value}
              type="button"
              className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-sm hover:bg-muted/60"
              onClick={() => onValuesChange(active ? selected.filter((v) => v !== item.value) : [...selected, item.value])}
            >
              <span className={cn("flex size-3.5 items-center justify-center rounded border text-[9px]", active ? "border-info bg-info/20" : "border-border")}>
                {active ? "✓" : ""}
              </span>
              <span className="flex-1 truncate">{item.label ?? item.value}</span>
              {item.frequency ? (
                <span className="text-[10px] tabular-nums text-muted-foreground">{item.frequency.toLocaleString("en-IN")}</span>
              ) : null}
            </button>
          );
        })}
        {!options.length && domain && !valuesQuery.isPending && !valuesQuery.isError ? (
          <p className="px-3 py-2 text-[11px] text-muted-foreground">No matching values.</p>
        ) : null}
      </SearchableMenu>
      {onRemove ? (
        <Button type="button" size="sm" variant="ghost" className="mt-5 h-10" onClick={onRemove}>
          Remove
        </Button>
      ) : (
        <span className="hidden md:block" />
      )}
    </div>
  );
}

export function isExcluded(operator: string | undefined): boolean {
  return ["!=", "<>", "not_in", "NOT IN"].includes((operator ?? "=").trim());
}

/** "Only show groups where <metric> > N": a threshold on the primary metric (SQL HAVING). */
function ValueFilterRow({
  metricLabel,
  metricFormat,
  hasBreakdown,
  value,
  onChange,
}: {
  metricLabel: string | null;
  metricFormat?: string;
  hasBreakdown: boolean;
  value: AnalyticsValueFilter | null;
  onChange: (value: AnalyticsValueFilter | null) => void;
}) {
  const [draft, setDraft] = React.useState(value ? String(value.value) : "");
  const [operator, setOperator] = React.useState<AnalyticsValueFilter["operator"]>(value?.operator ?? ">");
  if (!metricLabel) return null;
  const number = Number(draft);
  const valid = draft.trim() !== "" && Number.isFinite(number);
  const preview = valid ? formatCell(number, metricFormat === "currency" ? "revenue" : "value", metricFormat) : null;
  return (
    <div className="mt-3 border-t border-border/50 pt-3">
      <p className="mb-1 text-[11px] text-muted-foreground">
        {hasBreakdown ? "Only show groups where" : "Only show the total if"} {metricLabel.toLowerCase()} is
      </p>
      <form
        className="flex flex-wrap items-center gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          if (valid) onChange({ operator, value: number });
        }}
      >
        <select
          aria-label="Threshold comparison"
          className="h-9 rounded-[var(--radius-control)] border border-border bg-background px-2 text-sm"
          value={operator}
          onChange={(event) => setOperator(event.target.value as AnalyticsValueFilter["operator"])}
        >
          {VALUE_OPERATORS.map((op) => (
            <option key={op} value={op}>
              {{ ">": "above", ">=": "at least", "<": "below", "<=": "at most" }[op]}
            </option>
          ))}
        </select>
        <Input
          aria-label="Threshold value"
          inputMode="decimal"
          className="h-9 w-40 text-sm"
          placeholder={metricFormat === "currency" ? "e.g. 1000000000" : "e.g. 100"}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
        />
        <Button type="submit" size="sm" variant="secondary" disabled={!valid}>
          Apply
        </Button>
        {value ? (
          <Button type="button" size="sm" variant="ghost" onClick={() => onChange(null)}>
            Remove
          </Button>
        ) : null}
        {preview ? <span className="text-[11px] text-muted-foreground">= {preview}</span> : null}
      </form>
    </div>
  );
}

function SearchableMenu({
  label,
  placeholder,
  display,
  query,
  onQuery,
  disabled,
  children,
}: {
  label: string;
  placeholder: string;
  display: string;
  query: string;
  onQuery: (value: string) => void;
  disabled?: boolean;
  children: React.ReactNode;
}) {
  const [open, setOpen] = React.useState(false);
  return (
    <div className="relative">
      <p className="mb-1 text-[11px] text-muted-foreground">{label}</p>
      <button
        type="button"
        disabled={disabled}
        className="flex h-10 w-full items-center justify-between rounded-[var(--radius-control)] border border-border bg-background px-3 text-left text-sm disabled:opacity-50"
        onClick={() => setOpen((value) => !value)}
      >
        <span className="truncate">{display}</span>
        <ChevronDown className="size-3.5 shrink-0 text-muted-foreground" />
      </button>
      {open && !disabled ? (
        <div className="absolute z-30 mt-1 w-full overflow-hidden rounded-xl border border-border/70 bg-surface-raised shadow-lg">
          <div className="border-b border-border/50 p-2">
            <Input autoFocus value={query} onChange={(event) => onQuery(event.target.value)} placeholder={placeholder} className="h-8 text-xs" />
          </div>
          <div className="max-h-48 overflow-y-auto py-1">{children}</div>
        </div>
      ) : null}
    </div>
  );
}

function toChartKind(viz: AnalyticsVizKind, fallback: string | undefined): ChartKind {
  if (viz === "pie" || viz === "donut") return "pie";
  if (viz === "line" || viz === "area" || viz === "scatter" || viz === "bar") return viz;
  if (fallback === "pie" || fallback === "line" || fallback === "area" || fallback === "scatter") return fallback;
  return "bar";
}

export function ResultPreview({
  result,
  viz,
  tab,
  filterLabel,
  onFilterValue,
  pickHint,
  totalColumns,
}: {
  result: AnalyticsRunResponse;
  viz: AnalyticsVizKind;
  tab: "chart" | "table" | "narration";
  filterLabel: string | null;
  onFilterValue?: (value: string) => void;
  /** What clicking a bar or row does (drill down or focus). */
  pickHint?: string;
  /** Additive metric columns that may be summed into a Total row. */
  totalColumns?: Set<string>;
}) {
  const [insightDepth, setInsightDepth] = React.useState<InsightDepth>("executive");
  const [sort, setSort] = React.useState<{ column: string; desc: boolean } | null>(null);
  const [pivoted, setPivoted] = React.useState(false);
  const sortedRows = React.useMemo(() => sortRows(result.rows, sort), [result.rows, sort]);
  const comparison = (result.meta?.comparison ?? null) as AnalyticsComparison | null;
  const totals = React.useMemo(
    () => totalsRow(result.columns, result.rows, totalColumns, comparison),
    [result.columns, result.rows, totalColumns, comparison],
  );
  const meta = result.meta ?? {};
  const metricFormat = typeof meta.metricFormat === "string" ? meta.metricFormat : undefined;
  const notes = Array.isArray(meta.notes) ? (meta.notes as string[]) : [];
  const warnings = Array.isArray(meta.warnings) ? (meta.warnings as string[]) : [];
  const narration = result.insights?.narration
    ? ({
        summary: result.insights.narration.summary,
        highlights: result.insights.narration.highlights ?? [],
        insight: result.insights.narration.insight ?? null,
        focus: result.insights.narration.focus ?? null,
      } as NarrationSections)
    : undefined;

  if (!result.rows.length) {
    return (
      <div className="flex min-h-[240px] flex-col items-center justify-center rounded-xl border border-dashed border-border/70 bg-muted/20 px-4 text-center">
        <p className="text-sm font-medium">No data for this selection</p>
        <p className="mt-1 max-w-sm text-xs text-muted-foreground">
          Widen the date range or remove a filter. {meta.dataAsOf ? `Data runs through ${String(meta.dataAsOf)}.` : ""}
        </p>
      </div>
    );
  }

  if (tab === "narration") {
    const executive = result.insights?.executive;
    if (!executive && !narration) {
      return <p className="py-8 text-center text-sm text-muted-foreground">No insight is available for this result.</p>;
    }
    return (
      <InsightSummary
        executive={executive || narration?.summary || ""}
        analyst={result.insights?.analyst || executive || ""}
        narration={narration}
        depth={insightDepth}
        onDepthChange={setInsightDepth}
      />
    );
  }

  const footer = (
    <>
      {comparison ? (
        <p className="mt-2 text-[11px] text-muted-foreground">
          Compared with {comparison.label}: same filters, the same number of days, ending at the same point in the period.
        </p>
      ) : null}
      {narration ? <InsightCard narration={narration} /> : null}
      {[...warnings, ...notes].length ? (
        <ul className="mt-2 space-y-0.5 text-[11px] text-muted-foreground">
          {[...warnings, ...notes].map((note) => (
            <li key={note} className="flex items-start gap-1.5">
              <Info className="mt-0.5 size-3 shrink-0" />
              {note}
            </li>
          ))}
        </ul>
      ) : null}
    </>
  );

  if (tab === "table" || viz === "table" || !result.chart) {
    if (viz === "kpi" || (!result.chart && result.rows.length === 1)) {
      const key = String(meta.valueColumn ?? result.columns[result.columns.length - 1] ?? "");
      return (
        <div>
          <div className="flex h-[220px] flex-col items-center justify-center rounded-xl bg-gradient-to-b from-info/10 to-transparent">
            <p className="text-xs uppercase tracking-[0.16em] text-muted-foreground">{result.title}</p>
            <p className="mt-2 text-4xl font-semibold tracking-tight tabular-nums">
              {formatCell(result.rows[0]?.[key], key, metricFormat)}
            </p>
            {comparison ? (
              <p className="mt-2 flex items-center gap-2 text-sm">
                <ChangeBadge value={comparison.changePct} />
                <span className="text-muted-foreground">
                  vs {formatCell(comparison.previous, key, metricFormat)} in {comparison.label}
                </span>
              </p>
            ) : null}
          </div>
          {footer}
        </div>
      );
    }
    const labelCol = filterLabel ? result.columns[0] : null;
    const valueKey = String(meta.valueColumn ?? "");
    const categories = categoryColumns(result.columns, result.rows, [valueKey]);
    const canPivot = categories.length >= 2 && result.columns.includes(valueKey);
    const pivotToggle = canPivot ? (
      <div className="mb-2 inline-flex rounded-lg border border-border/60 bg-muted/30 p-0.5 text-[11px]" role="group" aria-label="Table layout">
        {[
          { id: false, label: "Rows" },
          { id: true, label: `Pivot by ${columnLabel(categories[1]!)}` },
        ].map((option) => (
          <button
            key={String(option.id)}
            type="button"
            aria-pressed={pivoted === option.id}
            className={cn("rounded-md px-2.5 py-1 font-medium", pivoted === option.id ? "bg-background shadow-sm" : "text-muted-foreground hover:text-foreground")}
            onClick={() => setPivoted(option.id)}
          >
            {option.label}
          </button>
        ))}
      </div>
    ) : null;
    if (canPivot && pivoted) {
      return (
        <div>
          {pivotToggle}
          <PivotTable
            rows={result.rows}
            rowKey={categories[0]!}
            columnKey={categories[1]!}
            valueKey={valueKey}
            format={(value) => formatCell(value, valueKey, metricFormat)}
            showTotals={Boolean(totalColumns?.has(valueKey))}
          />
          {footer}
        </div>
      );
    }
    return (
      <div>
        {pivotToggle}
        <div className="max-h-[420px] overflow-auto rounded-xl border border-border/50">
          <table className="w-full text-left text-xs">
            <thead className="sticky top-0 bg-surface-raised">
              <tr>
                {result.columns.map((column) => {
                  const active = sort?.column === column;
                  return (
                    <th
                      key={column}
                      aria-sort={active ? (sort.desc ? "descending" : "ascending") : "none"}
                      className="whitespace-nowrap border-b border-border px-0 py-0 font-semibold"
                    >
                      <button
                        type="button"
                        className="flex w-full items-center gap-1 px-3 py-2 text-left hover:bg-muted/40"
                        title={`Sort by ${columnLabel(column)}`}
                        onClick={() =>
                          setSort((prev) =>
                            prev?.column !== column
                              ? { column, desc: true }
                              : prev.desc
                                ? { column, desc: false }
                                : null,
                          )
                        }
                      >
                        {columnLabel(column)}
                        <span aria-hidden="true" className={cn("text-[9px]", active ? "text-foreground" : "text-transparent")}>
                          {active && !sort.desc ? "▲" : "▼"}
                        </span>
                      </button>
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {sortedRows.map((row, index) => (
                <tr
                  key={index}
                  className={cn("odd:bg-muted/20", onFilterValue && labelCol && "cursor-pointer hover:bg-info/10")}
                  onClick={() => {
                    const raw = labelCol ? row[labelCol] : null;
                    if (onFilterValue && raw != null && String(raw)) onFilterValue(String(raw));
                  }}
                  title={onFilterValue && pickHint ? pickHint : undefined}
                >
                  {result.columns.map((column) => (
                    <td key={column} className="whitespace-nowrap border-b border-border/40 px-3 py-1.5 tabular-nums">
                      {comparison && column === comparison.changeColumn ? (
                        <ChangeBadge value={typeof row[column] === "number" ? (row[column] as number) : null} />
                      ) : (
                        formatCell(row[column], column, metricFormat)
                      )}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
            {totals ? (
              <tfoot className="sticky bottom-0 bg-surface-raised">
                <tr className="font-semibold">
                  {result.columns.map((column, index) => (
                    <td key={column} className="whitespace-nowrap border-t border-border px-3 py-2 tabular-nums">
                      {comparison && column === comparison.changeColumn && column in totals ? (
                        <ChangeBadge value={totals[column] ?? null} />
                      ) : column in totals
                        ? formatCell(totals[column], column, metricFormat)
                        : index === 0
                          ? meta.truncated || LIMITED_ANALYSES.has(meta.analysis as AnalyticsAnalysisKind)
                            ? "Total of shown rows"
                            : "Total"
                          : ""}
                    </td>
                  ))}
                </tr>
              </tfoot>
            ) : null}
          </table>
          {onFilterValue && pickHint ? <p className="px-3 py-2 text-[10px] text-muted-foreground">{pickHint}</p> : null}
        </div>
        {footer}
      </div>
    );
  }

  const chart = result.chart;
  const points = chart.points.length ? chart.points : result.rows;
  const pointKeys = Object.keys(points[0] ?? {});
  if (viz === "heatmap" || viz === "treemap") {
    const format = (value: number) => formatCell(value, chart.y, metricFormat);
    const pick = onFilterValue ? (label: string) => onFilterValue(label) : undefined;
    const categories = categoryColumns(result.columns, result.rows, [chart.y]);
    return (
      <div>
        {viz === "heatmap" && categories.length >= 2 ? (
          <MatrixHeatmap rows={result.rows} rowKey={categories[0]!} columnKey={categories[1]!} valueKey={chart.y} format={format} onPick={pick} />
        ) : viz === "heatmap" ? (
          <HeatmapPreview points={points} labelCol={chart.x} valueCol={chart.y} metricFormat={metricFormat} />
        ) : (
          <Treemap
            title={result.title}
            items={points.map((row) => ({ label: formatCell(row[chart.x], chart.x), value: Number(row[chart.y]) || 0 }))}
            format={format}
            onPick={pick}
          />
        )}
        {pick && pickHint ? <p className="mt-1 text-[10px] text-muted-foreground">{pickHint}</p> : null}
        {footer}
      </div>
    );
  }
  const chartType = toChartKind(viz, chart.type);
  return (
    <div>
      <ResultChart
        rows={points}
        metricFormat={metricFormat}
        columns={pointKeys}
        xKey={chart.x}
        yKey={chart.y}
        series={chart.series ?? []}
        initialType={chartType}
        onPointClick={
          onFilterValue
            ? (row) => {
                const raw = row[chart.x];
                if (raw != null && String(raw)) onFilterValue(String(raw));
              }
            : undefined
        }
        pointClickLabel={pickHint}
        hideTypeSelect
        className={cn("w-full", chartType === "pie" && "max-w-xl")}
      />
      {chart.note ? <p className="mt-1 text-[11px] text-muted-foreground">{chart.note}</p> : null}
      {footer}
    </div>
  );
}

/**
 * Sums of additive metric columns; with a comparison, the previous column is summed too
 * and the total's change is recomputed from the two sums (never a sum of percentages).
 */
export function totalsRow(
  columns: string[],
  rows: Array<Record<string, unknown>>,
  totalColumns: Set<string> | undefined,
  comparison: AnalyticsComparison | null,
): Record<string, number | null> | null {
  const summed = columns.filter((c) => totalColumns?.has(c));
  if (!summed.length || rows.length < 2) return null;
  const sum = (column: string) =>
    rows.reduce((total, row) => total + (typeof row[column] === "number" ? (row[column] as number) : 0), 0);
  const totals: Record<string, number | null> = Object.fromEntries(summed.map((c) => [c, sum(c)]));
  if (comparison && comparison.metricColumn in totals && columns.includes(comparison.previousColumn)) {
    const current = totals[comparison.metricColumn] ?? 0;
    // Rows without a previous value would understate the previous total; leave it blank then.
    const complete = rows.every((row) => typeof row[comparison.previousColumn] === "number");
    const previous = complete ? sum(comparison.previousColumn) : null;
    totals[comparison.previousColumn] = previous;
    totals[comparison.changeColumn] = previous ? Math.round((10000 * (current - previous)) / Math.abs(previous)) / 100 : null;
  }
  return totals;
}

function ChangeBadge({ value }: { value: number | null }) {
  if (value == null || !Number.isFinite(value)) return <span className="text-muted-foreground">—</span>;
  const up = value > 0;
  const flat = value === 0;
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-full px-1.5 py-0.5 text-[11px] font-semibold tabular-nums",
        flat ? "bg-muted text-muted-foreground" : up ? "bg-success/15 text-success" : "bg-danger/15 text-danger",
      )}
    >
      {flat ? "" : up ? "▲ " : "▼ "}
      {Math.abs(value).toFixed(1)}%
    </span>
  );
}

/** Numbers compare numerically, everything else as text; blanks always sort last. */
export function sortRows(
  rows: Array<Record<string, unknown>>,
  sort: { column: string; desc: boolean } | null,
): Array<Record<string, unknown>> {
  if (!sort) return rows;
  const { column, desc } = sort;
  return [...rows].sort((a, b) => {
    const x = a[column];
    const y = b[column];
    const blankX = x == null || x === "";
    const blankY = y == null || y === "";
    if (blankX || blankY) return blankX === blankY ? 0 : blankX ? 1 : -1;
    const order =
      typeof x === "number" && typeof y === "number"
        ? x - y
        : String(x).localeCompare(String(y), undefined, { numeric: true });
    return desc ? -order : order;
  });
}

function InsightCard({ narration }: { narration: NarrationSections }) {
  return (
    <div className="mt-3 rounded-xl border border-info/25 bg-info/5 px-3 py-2.5 text-sm">
      <p className="flex items-start gap-2 font-medium">
        <Lightbulb className="mt-0.5 size-4 shrink-0 text-info" />
        {narration.summary}
      </p>
      {narration.highlights.length ? (
        <ul className="mt-1.5 list-disc space-y-0.5 pl-10 text-xs text-muted-foreground">
          {narration.highlights.slice(0, 4).map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      ) : null}
      {narration.insight ? <p className="mt-1.5 pl-6 text-xs">{narration.insight}</p> : null}
    </div>
  );
}

function HeatmapPreview({
  points,
  labelCol,
  valueCol,
  metricFormat,
}: {
  points: Array<Record<string, unknown>>;
  labelCol: string;
  valueCol: string;
  metricFormat?: string;
}) {
  const max = Math.max(...points.map((row) => Math.abs(Number(row[valueCol]) || 0)), 1);
  return (
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-4">
      {points.slice(0, 24).map((row, index) => {
        const intensity = Math.abs(Number(row[valueCol]) || 0) / max;
        return (
          <div
            key={index}
            className="rounded-xl border border-border/50 px-3 py-3 text-xs"
            style={{ background: `color-mix(in oklab, hsl(var(--info)) ${Math.round(intensity * 55)}%, transparent)` }}
          >
            <p className="truncate font-medium">{formatCell(row[labelCol], labelCol)}</p>
            <p className="mt-1 tabular-nums text-muted-foreground">{formatCell(row[valueCol], valueCol, metricFormat)}</p>
          </div>
        );
      })}
    </div>
  );
}

function EmptyPreview({
  starters,
  onPick,
}: {
  starters: Array<{ label: string; description?: string; spec: AnalyticsSpec }>;
  onPick: (item: { label: string; spec: AnalyticsSpec }) => void;
}) {
  return (
    <div className="flex min-h-[300px] flex-col justify-center rounded-xl border border-dashed border-border/70 bg-gradient-to-b from-muted/30 to-transparent px-4 py-8">
      <div className="text-center">
        <span className="mx-auto flex size-11 items-center justify-center rounded-2xl bg-primary/10 text-primary">
          <BarChart3 className="size-5" />
        </span>
        <p className="mt-3 text-sm font-semibold">Start with a proven analysis</p>
        <p className="mx-auto mt-1 max-w-md text-xs text-muted-foreground">
          Pick a starter to see it run, or build your own with metrics, breakdowns and an analysis on the left.
        </p>
      </div>
      {starters.length ? (
        <div className="mx-auto mt-5 grid w-full max-w-3xl gap-2 sm:grid-cols-2 lg:grid-cols-3">
          {starters.map((item) => {
            const Icon = starterIcon(item.spec);
            return (
              <button
                key={item.label}
                type="button"
                onClick={() => onPick(item)}
                className="group flex items-center gap-3 rounded-xl border border-border/70 bg-surface-raised px-3 py-2.5 text-left shadow-[var(--shadow-card)] transition-all duration-200 hover:-translate-y-0.5 hover:border-primary/40 hover:shadow-[var(--shadow-raised)] focus-visible:outline-ring"
              >
                <span className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
                  <Icon className="size-4" />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-xs font-semibold">{item.label}</span>
                  {item.description ? <span className="block truncate text-[11px] text-muted-foreground">{item.description}</span> : null}
                </span>
                <Play className="size-3.5 shrink-0 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100" />
              </button>
            );
          })}
        </div>
      ) : null}
    </div>
  );
}

function starterIcon(spec: AnalyticsSpec): React.ComponentType<{ className?: string }> {
  if (spec.viz === "heatmap") return Grid3x3;
  if (spec.compareTo) return GitCompareArrows;
  if (spec.analysis === "contribution") return PieChart;
  if (spec.analysis === "trend" || spec.dimensions.some((d) => TIME_DIMENSIONS.has(d))) return LineChart;
  if (spec.analysis === "actual_vs_target") return Gauge;
  return BarChart3;
}

function AnalysisActions({
  result,
  saveTitle,
  onSaveTitle,
  onSave,
  onDuplicate,
  onCopyLink,
  onSendToReport,
  sendBlocker,
  canDelete,
  deleteName,
  onDelete,
  onExportCsv,
  saving,
}: {
  result: AnalyticsRunResponse | null;
  saveTitle: string;
  onSaveTitle: (value: string) => void;
  onSave: () => void;
  onDuplicate: () => void;
  onCopyLink?: () => void;
  onSendToReport?: () => void;
  sendBlocker: string | null;
  canDelete: boolean;
  deleteName: string;
  onDelete: () => void;
  onExportCsv: () => void;
  saving: boolean;
}) {
  const [confirming, setConfirming] = React.useState(false);
  if (confirming && canDelete) {
    return (
      <div role="alertdialog" aria-label="Confirm delete" className="flex flex-wrap items-center gap-2 rounded-xl border border-danger/40 bg-danger/10 px-3 py-1.5 text-xs">
        <span>
          Delete “{deleteName}”? This can&apos;t be undone.
        </span>
        <Button
          type="button"
          size="sm"
          variant="secondary"
          className="h-7 text-danger"
          autoFocus
          onClick={() => {
            setConfirming(false);
            onDelete();
          }}
        >
          <Trash2 className="size-3.5" />
          Delete
        </Button>
        <Button type="button" size="sm" variant="ghost" className="h-7" onClick={() => setConfirming(false)}>
          Cancel
        </Button>
      </div>
    );
  }
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Input
        value={saveTitle}
        onChange={(event) => onSaveTitle(event.target.value)}
        placeholder={result?.title ?? "Analysis name"}
        className="h-8 w-40 text-xs sm:w-52"
      />
      <Button type="button" size="sm" variant="secondary" disabled={saving} onClick={onSave}>
        <Save className="size-3.5" />
        Save
      </Button>
      <Button type="button" size="sm" variant="ghost" onClick={onDuplicate}>
        <Copy className="size-3.5" />
        Duplicate
      </Button>
      <Button
        type="button"
        size="sm"
        variant="ghost"
        disabled={!canDelete}
        title={canDelete ? undefined : "Only saved analyses can be deleted"}
        onClick={() => setConfirming(true)}
      >
        <Trash2 className="size-3.5" />
        Delete
      </Button>
      <Button type="button" size="sm" variant="ghost" disabled={!result?.rows.length} onClick={onExportCsv}>
        <Download className="size-3.5" />
        CSV
      </Button>
      {onCopyLink ? (
        <Button type="button" size="sm" variant="ghost" onClick={onCopyLink} title="Copy a link that reopens this selection">
          <Link2 className="size-3.5" />
          Link
        </Button>
      ) : null}
      {onSendToReport ? (
        <Button
          type="button"
          size="sm"
          variant="secondary"
          disabled={Boolean(sendBlocker) || saving}
          title={sendBlocker ?? "Saves this analysis and adds it to the open Auto Report (or starts one)"}
          onClick={onSendToReport}
        >
          <Send className="size-3.5" />
          Add to report
        </Button>
      ) : null}
    </div>
  );
}

