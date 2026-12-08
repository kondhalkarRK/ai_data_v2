import type { AnalyticsCapabilities, AnalyticsSpec } from "@nql/shared-types";

import { COMPARABLE_ANALYSES_IDS, SINGLE_METRIC_ANALYSES } from "@/lib/analytics/helpers";

/**
 * The "recipe" of an analysis: which fields it needs, in which role. The builder asks for
 * exactly these slots (analysis first, then metric and fields), so users never have to
 * guess what an analysis requires. Shape rules come from the API capabilities.
 */
export type AnalysisCap = AnalyticsCapabilities["analyses"][number];
type Caps = Pick<AnalyticsCapabilities, "dimensions" | "metrics">;

export type SlotKind = "time" | "category" | "any";

export interface DimensionSlot {
  id: string;
  label: string;
  hint: string;
  kind: SlotKind;
  required: boolean;
  /** Most picks this slot takes. */
  max: number;
}

export interface Recipe {
  metricMax: number;
  additiveOnly: boolean;
  slots: DimensionSlot[];
  /** Compare values: the values of the compared field are picked as a filter (2 or more). */
  needsValues: boolean;
}

const BY_LABEL: Record<string, string> = {
  top_n: "Rank",
  bottom_n: "Rank",
  contribution: "Share of",
  pareto: "By",
  quartiles: "By",
  outliers: "By",
  above_average: "By",
  growth_contribution: "Drivers by",
  comparison: "Compare",
};

export function recipeFor(analysis: AnalysisCap | undefined, spec: AnalyticsSpec, caps: Caps | undefined): Recipe {
  const id = analysis?.id ?? spec.analysis;
  const time = analysis?.time ?? "optional";
  const minCats = analysis?.minCategories ?? 0;
  const maxCats = analysis?.maxCategories ?? 3;
  const maxDims = analysis?.maxDimensions ?? 3;
  const base = {
    metricMax: SINGLE_METRIC_ANALYSES.has(id) ? 1 : 3,
    additiveOnly: Boolean(analysis?.additiveOnly),
    needsValues: id === "comparison",
  };
  if (id === "top_n_per_group") {
    return {
      ...base,
      slots: [
        { id: "group", label: "Within each", hint: "The group, e.g. Brand or Month", kind: "any", required: true, max: 1 },
        { id: "item", label: "Rank", hint: "What to rank inside each group, e.g. Model", kind: "category", required: true, max: 1 },
      ],
    };
  }
  if (id === "ranking") {
    return {
      ...base,
      slots: [
        { id: "item", label: "Rank", hint: "What to rank, e.g. Dealer", kind: "category", required: true, max: 1 },
        { id: "group", label: "Within", hint: "Optional: rank inside each group or period", kind: "any", required: false, max: 1 },
      ],
    };
  }
  const slots: DimensionSlot[] = [];
  const timeIds = timeDimensionIds(caps);
  const timePicked = spec.dimensions.some((d) => timeIds.has(d)) ? 1 : 0;
  if (time !== "forbidden") {
    slots.push({
      id: "time",
      label: time === "required" ? "Over time" : "Time",
      hint: time === "required" ? "Month, Quarter or Year" : "Optional: a trend by Month, Quarter or Year",
      kind: "time",
      required: time === "required",
      max: 1,
    });
  }
  const catRoom = Math.max(0, Math.min(maxCats, maxDims - (time === "required" ? 1 : timePicked)));
  if (maxCats > 0) {
    slots.push({
      id: "breakdown",
      label: BY_LABEL[id] ?? (minCats ? "By" : "Split by"),
      hint: minCats ? "A business field, e.g. Brand or Region" : "Optional: Brand, Region, Model…",
      kind: "category",
      required: minCats > 0,
      max: Math.max(1, catRoom),
    });
  }
  return { ...base, slots };
}

export function timeDimensionIds(caps: Caps | undefined): Set<string> {
  return new Set(["month", "quarter", "year", ...(caps?.dimensions ?? []).filter((d) => d.time).map((d) => d.id)]);
}

/** Which of the chosen dimensions sits in which slot. */
export function assignSlots(recipe: Recipe, dimensions: string[], caps: Caps | undefined): Record<string, string[]> {
  const timeIds = timeDimensionIds(caps);
  const out: Record<string, string[]> = Object.fromEntries(recipe.slots.map((s) => [s.id, [] as string[]]));
  const ids = new Set(recipe.slots.map((s) => s.id));
  if (ids.has("group") && ids.has("item")) {
    const ranking = recipe.slots[0]?.id === "item";
    if (ranking) {
      // Ranking ranks the last business field; anything before it is the "within" group.
      const cats = dimensions.filter((d) => !timeIds.has(d));
      const item = cats.at(-1);
      out.item = item ? [item] : [];
      out.group = dimensions.filter((d) => d !== item).slice(0, 1);
    } else {
      out.group = dimensions.slice(0, 1);
      out.item = dimensions.slice(1, 2);
    }
    return out;
  }
  for (const id of dimensions) {
    const slot = recipe.slots.find((s) => (s.kind === "time" ? timeIds.has(id) : !timeIds.has(id)) && out[s.id]!.length < s.max);
    if (slot) out[slot.id]!.push(id);
  }
  return out;
}

/** Spec dimension order for the slots: group before item; time before breakdown. */
export function dimensionsFromSlots(recipe: Recipe, picks: Record<string, string[]>): string[] {
  const order = recipe.slots.some((s) => s.id === "item") ? ["group", "item"] : recipe.slots.map((s) => s.id);
  return [...new Set(order.flatMap((id) => picks[id] ?? []))];
}

/**
 * Switching analysis keeps what still fits (metric, time, breakdowns) and drops what
 * doesn't, instead of leaving the user with errors to clear.
 */
export function fitToAnalysis(prev: AnalyticsSpec, analysis: AnalysisCap, caps: Caps | undefined): AnalyticsSpec {
  const next: AnalyticsSpec = { ...prev, analysis: analysis.id };
  const recipe = recipeFor(analysis, next, caps);
  const timeIds = timeDimensionIds(caps);
  // A totals-only analysis prefers a chosen total over a rate before trimming to its limit.
  let metrics = prev.metrics;
  if (recipe.additiveOnly && caps) {
    const additive = new Set(caps.metrics.filter((m) => m.additive).map((m) => m.id));
    const kept = metrics.filter((m) => additive.has(m));
    metrics = kept.length ? kept : metrics;
  }
  metrics = metrics.slice(0, recipe.metricMax);
  // Business fields first so a one-slot analysis keeps the breakdown, not the time grain.
  const time = prev.dimensions.filter((d) => timeIds.has(d));
  const cats = prev.dimensions.filter((d) => !timeIds.has(d));
  const picks: Record<string, string[]> = Object.fromEntries(recipe.slots.map((s) => [s.id, [] as string[]]));
  if (picks.group && picks.item) {
    if (recipe.slots[0]?.id === "item") {
      picks.item = cats.slice(-1);
      picks.group = [...cats.slice(0, -1), ...time].slice(0, 1);
    } else {
      picks.group = cats.length >= 2 ? cats.slice(0, 1) : time.slice(0, 1);
      picks.item = cats.length >= 2 ? cats.slice(1, 2) : cats.slice(0, 1);
    }
  } else {
    const timeSlot = recipe.slots.find((s) => s.kind === "time");
    if (timeSlot) picks.time = time.slice(0, 1);
    const breakdown = recipe.slots.find((s) => s.id === "breakdown");
    if (breakdown) {
      const room = recipeFor(analysis, { ...next, dimensions: picks.time ?? [] }, caps).slots.find((s) => s.id === "breakdown")?.max ?? 1;
      picks.breakdown = cats.slice(0, room);
    }
  }
  next.metrics = metrics;
  next.dimensions = dimensionsFromSlots(recipe, picks);
  if (next.compareTo && !COMPARABLE_ANALYSES_IDS.has(analysis.id) && analysis.id !== "growth_contribution") next.compareTo = null;
  return next;
}

/** The first required field still empty, so the bar can point at it. */
export function nextMissing(recipe: Recipe, spec: AnalyticsSpec, picks: Record<string, string[]>, valuesChosen: number): string | null {
  if (!spec.metrics.length) return "metric";
  const empty = recipe.slots.find((s) => s.required && !(picks[s.id]?.length));
  if (empty) return empty.id;
  if (recipe.needsValues && valuesChosen < 2) return "values";
  return null;
}
