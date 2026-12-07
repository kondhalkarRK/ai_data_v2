import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import type { AnalyticsCapabilities, AnalyticsComparison, AnalyticsRunResponse, AnalyticsSpec } from "@nql/shared-types";
import {
  ResultPreview,
  comparisonBlocker,
  decodeSpec,
  drillStep,
  encodeSpec,
  isExcluded,
  totalsRow,
} from "@/components/analytics-builder/analytics-builder-shell";
import { EMPTY_SPEC } from "@/hooks/use-analytics";

const caps = {
  metrics: [],
  analyses: [],
  filterDomains: [],
  datePresets: [],
  dimensions: [
    { id: "month", label: "Month", group: "Time", time: true },
    { id: "make", label: "Brand", group: "Vehicle", time: false, filterDomain: "make", drillTo: "car_type" },
    { id: "car_type", label: "Vehicle Type", group: "Vehicle", time: false, filterDomain: "car_type", drillTo: "model" },
    { id: "model", label: "Model", group: "Vehicle", time: false, filterDomain: "model" },
  ],
} as unknown as AnalyticsCapabilities;
const spec = (extra: Partial<AnalyticsSpec>): AnalyticsSpec => ({ ...EMPTY_SPEC, metrics: ["revenue"], ...extra });

it("explains when a comparison can't apply", () => {
  expect(comparisonBlocker(spec({ dimensions: ["make"], datePreset: "ytd" }), caps)).toBeNull();
  expect(comparisonBlocker(spec({ dimensions: ["month"], datePreset: "ytd" }), caps)).toMatch(/time breakdown/);
  expect(comparisonBlocker(spec({ dimensions: ["make"] }), caps)).toMatch(/date range/);
  expect(comparisonBlocker(spec({ analysis: "running_total", datePreset: "ytd" }), caps)).toMatch(/Standard/);
  expect(comparisonBlocker(spec({ analysis: "growth_contribution" }), caps)).toBeNull();
});

it("drills from the first category to the next pack level, once", () => {
  expect(drillStep(spec({ dimensions: ["month", "make"] }), caps)).toMatchObject({ from: "make", to: "car_type", domain: "make", toLabel: "Vehicle Type" });
  expect(drillStep(spec({ dimensions: ["model"] }), caps)).toBeNull();
  expect(drillStep(spec({ dimensions: ["make", "car_type"] }), caps)).toBeNull();
  expect(drillStep(null, caps)).toBeNull();
});

it("round-trips a selection through a compact, unicode-safe link", () => {
  const original = spec({
    dimensions: ["make"],
    datePreset: "ytd",
    compareTo: "previous_year",
    filters: [{ domain: "make", values: ["Škoda"], operator: "!=" }],
    valueFilter: { operator: ">", value: 1e9 },
  });
  const encoded = encodeSpec(original);
  expect(encoded).not.toMatch(/[+/=]/);
  expect(encoded.length).toBeLessThan(400); // empty-builder defaults are left out
  expect({ ...EMPTY_SPEC, ...decodeSpec(encoded) }).toEqual(original);
  expect(decodeSpec("not-base64!")).toBeNull();
  expect(decodeSpec(btoa(JSON.stringify({ metrics: [1] })))).toBeNull();
});

it("recognises exclude operators", () => {
  expect(isExcluded("!=")).toBe(true);
  expect(isExcluded("=")).toBe(false);
  expect(isExcluded(undefined)).toBe(false);
});

const comparison: AnalyticsComparison = {
  compareTo: "previous_year",
  label: "the same period a year earlier",
  metricColumn: "revenue",
  previousColumn: "previous_revenue",
  changeColumn: "change_pct",
  current: null,
  previous: null,
  changePct: null,
};

it("totals the previous period and recomputes the change from the sums", () => {
  const columns = ["make", "revenue", "previous_revenue", "change_pct"];
  const rows = [
    { make: "Tata", revenue: 120, previous_revenue: 100, change_pct: 20 },
    { make: "Kia", revenue: 30, previous_revenue: 50, change_pct: -40 },
  ];
  expect(totalsRow(columns, rows, new Set(["revenue"]), comparison)).toEqual({ revenue: 150, previous_revenue: 150, change_pct: 0 });
  // A row with no previous value: the previous total would be wrong, so it stays blank.
  const partial = [...rows, { make: "MG", revenue: 10, previous_revenue: null, change_pct: null }];
  expect(totalsRow(columns, partial, new Set(["revenue"]), comparison)).toEqual({ revenue: 160, previous_revenue: null, change_pct: null });
});

it("shows the change on a KPI", () => {
  const result: AnalyticsRunResponse = {
    title: "Revenue",
    columns: ["revenue", "previous_revenue", "change_pct"],
    rows: [{ revenue: 110, previous_revenue: 100, change_pct: 10 }],
    sql: "SELECT 1",
    chart: null,
    recommendedViz: "kpi",
    meta: { metricFormat: "integer", valueColumn: "revenue", comparison: { ...comparison, current: 110, previous: 100, changePct: 10 } },
  };
  render(<ResultPreview result={result} viz="kpi" tab="chart" filterLabel={null} />);
  expect(screen.getByText(/10\.0%/)).toBeInTheDocument();
  expect(screen.getByText(/in the same period a year earlier/)).toBeInTheDocument();
});
