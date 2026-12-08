import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { AnalyticsRunResponse } from "@nql/shared-types";
import { expect, it, vi } from "vitest";

import { ResultPreview } from "@/components/analytics-builder/analytics-builder-shell";
import { columnLabel, formatCell, recommendViz } from "@/lib/analytics/helpers";
import { EMPTY_SPEC } from "@/hooks/use-analytics";

const result = (rows: Array<Record<string, unknown>>, columns: string[]): AnalyticsRunResponse => ({
  title: "Revenue",
  columns,
  rows,
  sql: "SELECT 1",
  chart: null,
  recommendedViz: "table",
  meta: { valueColumn: "revenue" },
});

it("draws the pivot from two dimensions and explains what a one-dimension result needs", async () => {
  const two = result(
    [
      { make: "Tata", month: "2026-01", revenue: 10 },
      { make: "Tata", month: "2026-02", revenue: 12 },
      { make: "Kia", month: "2026-01", revenue: 7 },
    ],
    ["make", "month", "revenue"],
  );
  const { rerender } = render(<ResultPreview result={two} viz="table" tab="table" filterLabel={null} pivot onPivotChange={() => {}} />);
  expect(screen.getByRole("columnheader", { name: "2026-02" })).toBeInTheDocument();

  const need = vi.fn();
  const one = result([{ make: "Tata", revenue: 22 }, { make: "Kia", revenue: 7 }], ["make", "revenue"]);
  rerender(<ResultPreview result={one} viz="table" tab="table" filterLabel={null} pivot onPivotChange={() => {}} onNeedSecondDimension={need} />);
  expect(screen.getByRole("status")).toHaveTextContent("Pivot needs two dimensions");
  await userEvent.click(screen.getByRole("button", { name: "Add a dimension" }));
  expect(need).toHaveBeenCalled();
});

it("formats the new analysis columns as scores, not rupees", () => {
  expect(formatCell(2.345, "z_score", "currency")).toBe("2.35");
  expect(formatCell(118.26, "index_revenue", "currency")).toBe("118.3");
  expect(formatCell(1, "quartile", "currency")).toBe("1");
  expect(formatCell(42.5, "percentile_pct")).toBe("42.5%");
  expect(columnLabel("abc_class")).toBe("ABC class");
  expect(recommendViz({ ...EMPTY_SPEC, metrics: ["revenue"], dimensions: ["month", "make"], analysis: "indexed_trend" })).toBe("line");
  expect(recommendViz({ ...EMPTY_SPEC, metrics: ["revenue"], dimensions: ["model"], analysis: "pareto" })).toBe("bar");
});
