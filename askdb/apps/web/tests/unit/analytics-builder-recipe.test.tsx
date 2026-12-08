import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { AnalyticsSpec } from "@nql/shared-types";
import { expect, it, vi } from "vitest";

import { AnalysisGallery } from "@/components/analytics-builder/analysis-gallery";
import { type AnalysisCap, assignSlots, dimensionsFromSlots, fitToAnalysis, nextMissing, recipeFor } from "@/components/analytics-builder/recipe";
import { EMPTY_SPEC } from "@/hooks/use-analytics";

const caps = {
  metrics: [
    { id: "revenue", label: "Revenue", format: "currency", additive: true, supported: true },
    { id: "avg_price", label: "Avg price", format: "currency", additive: false, supported: true },
  ],
  dimensions: [
    { id: "month", label: "Month", group: "Time", time: true },
    { id: "make", label: "Brand", group: "Vehicle", time: false, filterDomain: "make" },
    { id: "model", label: "Model", group: "Vehicle", time: false },
    { id: "region", label: "Region", group: "Geography", time: false },
  ],
};
const a = (id: string, extra: Partial<AnalysisCap> = {}): AnalysisCap =>
  ({ id, label: id, group: "Basics", description: "", requirement: "", ...extra }) as AnalysisCap;
const spec = (patch: Partial<AnalyticsSpec>): AnalyticsSpec => ({ ...EMPTY_SPEC, ...patch });

const BASIC = a("basic");
const TREND = a("trend", { time: "required", maxCategories: 1, maxDimensions: 2 });
const PARETO = a("pareto", { group: "Distribution", time: "forbidden", minCategories: 1, maxCategories: 1, maxDimensions: 1, additiveOnly: true });
const PER_GROUP = a("top_n_per_group", { group: "Ranking", minCategories: 1, maxCategories: 2, maxDimensions: 2 });
const COMPARE = a("comparison", { minCategories: 1, maxCategories: 1, maxDimensions: 2 });

it("asks for exactly the fields each analysis needs, in its own words", () => {
  const trend = recipeFor(TREND, spec({ analysis: "trend" }), caps);
  expect(trend.slots.map((s) => [s.id, s.label, s.required])).toEqual([
    ["time", "Over time", true],
    ["breakdown", "Split by", false],
  ]);
  const pareto = recipeFor(PARETO, spec({ analysis: "pareto" }), caps);
  expect(pareto.slots.map((s) => s.id)).toEqual(["breakdown"]);
  expect(pareto.additiveOnly && pareto.metricMax === 1).toBe(true);
  expect(recipeFor(PER_GROUP, spec({ analysis: "top_n_per_group" }), caps).slots.map((s) => s.label)).toEqual(["Within each", "Rank"]);
  expect(recipeFor(COMPARE, spec({ analysis: "comparison" }), caps).needsValues).toBe(true);
});

it("points at the next empty required field", () => {
  const s = spec({ analysis: "trend", metrics: ["revenue"] });
  const recipe = recipeFor(TREND, s, caps);
  expect(nextMissing(recipe, spec({ analysis: "trend" }), {}, 0)).toBe("metric");
  expect(nextMissing(recipe, s, assignSlots(recipe, [], caps), 0)).toBe("time");
  expect(nextMissing(recipe, s, assignSlots(recipe, ["month"], caps), 0)).toBeNull();
  const compare = recipeFor(COMPARE, spec({ analysis: "comparison" }), caps);
  expect(nextMissing(compare, s, assignSlots(compare, ["make"], caps), 1)).toBe("values");
});

it("keeps what fits when the analysis changes", () => {
  const start = spec({ metrics: ["avg_price", "revenue"], dimensions: ["month", "make", "region"], compareTo: "previous_year" });
  const pareto = fitToAnalysis(start, PARETO, caps);
  expect(pareto.metrics).toEqual(["revenue"]); // totals only, one metric
  expect(pareto.dimensions).toEqual(["make"]); // the business field, not the month
  expect(pareto.compareTo).toBeNull();
  const trend = fitToAnalysis(start, TREND, caps);
  expect(trend.dimensions).toEqual(["month", "make"]);
  const perGroup = fitToAnalysis(spec({ metrics: ["revenue"], dimensions: ["make", "model"] }), PER_GROUP, caps);
  expect(perGroup.dimensions).toEqual(["make", "model"]);
  expect(fitToAnalysis(pareto, BASIC, caps).dimensions).toEqual(["make"]);
});

it("orders the group before the ranked field", () => {
  const recipe = recipeFor(PER_GROUP, spec({ analysis: "top_n_per_group" }), caps);
  expect(dimensionsFromSlots(recipe, { item: ["model"], group: ["month"] })).toEqual(["month", "model"]);
});

it("shows one family of analyses at a time and selects on click", async () => {
  const onSelect = vi.fn();
  render(<AnalysisGallery analyses={[BASIC, PARETO, PER_GROUP]} value="basic" onSelect={onSelect} />);
  expect(screen.getByRole("radio", { name: /basic/ })).toHaveAttribute("aria-checked", "true");
  expect(screen.queryByRole("radio", { name: /pareto/ })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("tab", { name: /Distribution/ }));
  await userEvent.click(screen.getByRole("radio", { name: /pareto/ }));
  expect(onSelect).toHaveBeenCalledWith(PARETO);
});
