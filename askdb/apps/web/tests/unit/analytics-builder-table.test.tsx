import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it } from "vitest";
import type { AnalyticsRunResponse } from "@nql/shared-types";
import { ResultPreview, sortRows } from "@/components/analytics-builder/analytics-builder-shell";

const rows = [
  { make: "Tata", revenue: 40 },
  { make: "Kia", revenue: null },
  { make: "Mahindra", revenue: 90 },
];
const result = (analysis: string, extra: Partial<AnalyticsRunResponse["meta"]> = {}): AnalyticsRunResponse => ({
  title: "Revenue by make",
  columns: ["make", "revenue"],
  rows,
  sql: "SELECT 1",
  chart: null,
  recommendedViz: "table",
  meta: { analysis: analysis as never, metricFormat: "integer", ...extra },
});

it("sorts numbers numerically and keeps blanks last in both directions", () => {
  expect(sortRows(rows, { column: "revenue", desc: true }).map((r) => r.make)).toEqual(["Mahindra", "Tata", "Kia"]);
  expect(sortRows(rows, { column: "revenue", desc: false }).map((r) => r.make)).toEqual(["Tata", "Mahindra", "Kia"]);
  expect(sortRows(rows, { column: "make", desc: false }).map((r) => r.make)).toEqual(["Kia", "Mahindra", "Tata"]);
  expect(sortRows(rows, null)).toBe(rows);
});

it("sorts from the column header and totals only additive columns", async () => {
  render(<ResultPreview result={result("trend")} viz="table" tab="table" filterLabel={null} totalColumns={new Set(["revenue"])} />);
  const table = screen.getByRole("table");
  expect(within(table).getByText("Total")).toBeInTheDocument();
  expect(within(table).getByText("₹130")).toBeInTheDocument();

  await userEvent.click(screen.getByRole("button", { name: "Revenue" }));
  expect(screen.getByRole("columnheader", { name: "Revenue" })).toHaveAttribute("aria-sort", "descending");
  const cells = within(table).getAllByRole("row").slice(1, 4).map((row) => within(row).getAllByRole("cell")[0]?.textContent);
  expect(cells).toEqual(["Mahindra", "Tata", "Kia"]);
});

it("labels a limited analysis total as the shown rows and skips non-additive columns", () => {
  for (const analysis of ["top_n", "basic"]) {
    const { unmount } = render(<ResultPreview result={result(analysis)} viz="table" tab="table" filterLabel={null} totalColumns={new Set(["revenue"])} />);
    expect(screen.getByText("Total of shown rows")).toBeInTheDocument();
    unmount();
  }
  const { unmount } = render(<ResultPreview result={result("trend", { truncated: true })} viz="table" tab="table" filterLabel={null} totalColumns={new Set(["revenue"])} />);
  expect(screen.getByText("Total of shown rows")).toBeInTheDocument();
  unmount();
  render(<ResultPreview result={result("basic")} viz="table" tab="table" filterLabel={null} totalColumns={new Set()} />);
  expect(screen.queryByText("Total")).not.toBeInTheDocument();
});
