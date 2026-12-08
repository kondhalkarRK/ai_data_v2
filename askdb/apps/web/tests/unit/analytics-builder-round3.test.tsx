import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { MatrixHeatmap, PivotTable, categoryColumns, pivot, squarify } from "@/components/analytics-builder/viz";
import { SavedLibrary } from "@/components/analytics-builder/saved-library";
import { apiClient } from "@/lib/api-client";

vi.mock("@/hooks/use-session", () => ({ useActiveIndustry: () => "automotive" }));

const rows = [
  { region: "West", car_type: "SUV", units: 40 },
  { region: "West", car_type: "Sedan", units: 10 },
  { region: "East", car_type: "SUV", units: 20 },
  { region: "East", car_type: "Hatchback", units: 5 },
];
const format = (value: number) => String(value);

it("finds label columns and cross-tabulates them", () => {
  expect(categoryColumns(["region", "car_type", "units"], rows, ["units"])).toEqual(["region", "car_type"]);
  const data = pivot(rows, "region", "car_type", "units");
  expect(data.rowLabels).toEqual(["West", "East"]);
  expect(data.columnLabels).toEqual(["SUV", "Sedan", "Hatchback"]);
  expect(data.rowTotals.get("West")).toBe(50);
  expect(data.columnTotals.get("SUV")).toBe(60);
  expect(data.grandTotal).toBe(75);
});

it("lays out a treemap whose areas match the values and fill the box", () => {
  const rects = squarify([{ label: "a", value: 6 }, { label: "b", value: 3 }, { label: "c", value: 1 }, { label: "zero", value: 0 }], 100, 60);
  expect(rects.map((r) => r.label)).toEqual(["a", "b", "c"]);
  const area = (label: string) => rects.find((r) => r.label === label)!;
  expect(area("a").w * area("a").h).toBeCloseTo(3600, 5);
  expect(area("c").w * area("c").h).toBeCloseTo(600, 5);
  for (const r of rects) {
    expect(r.x + r.w).toBeLessThanOrEqual(100.0001);
    expect(r.y + r.h).toBeLessThanOrEqual(60.0001);
  }
});

it("renders a two-way heatmap with clickable row labels and empty cells marked", async () => {
  const onPick = vi.fn();
  render(<MatrixHeatmap rows={rows} rowKey="region" columnKey="car_type" valueKey="units" format={format} onPick={onPick} />);
  expect(screen.getByTitle("West · SUV: 40")).toBeInTheDocument();
  expect(screen.getByTitle("West · Hatchback: no data")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "East" }));
  expect(onPick).toHaveBeenCalledWith("East");
});

it("shows pivot totals only when asked", () => {
  const { rerender } = render(<PivotTable rows={rows} rowKey="region" columnKey="car_type" valueKey="units" format={format} showTotals />);
  const table = screen.getByRole("table");
  expect(within(table).getByText("75")).toBeInTheDocument();
  rerender(<PivotTable rows={rows} rowKey="region" columnKey="car_type" valueKey="units" format={format} showTotals={false} />);
  expect(screen.queryByText("Total")).not.toBeInTheDocument();
});

it("lists saved analyses and reports in one searchable library", async () => {
  vi.spyOn(apiClient, "get").mockImplementation(async (path: string) => {
    if (path.endsWith("/analyses")) return [{ id: "a1", title: "Brand revenue", industry: "automotive", spec: {}, viz: "bar", createdAt: "", updatedAt: "2026-12-01T00:00:00Z" }] as never;
    if (path.endsWith("/bi/reports")) return [{ id: "r1", title: "CEO weekly", revision: 2, saved: true, state: { plan: { panels: [{}, {}] }, turns: [] } }] as never;
    return [] as never;
  });
  const onOpen = vi.fn();
  render(<SavedLibrary reports onOpen={onOpen} />);
  await userEvent.click(screen.getByRole("button", { name: "Library" }));
  expect(await screen.findByText("Brand revenue")).toBeInTheDocument();
  expect(screen.getByText("CEO weekly")).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText("Search the library"), "ceo");
  expect(screen.queryByText("Brand revenue")).not.toBeInTheDocument();
  await userEvent.click(screen.getByText("CEO weekly"));
  expect(onOpen).toHaveBeenCalledWith(expect.objectContaining({ kind: "report", id: "r1" }));
});
