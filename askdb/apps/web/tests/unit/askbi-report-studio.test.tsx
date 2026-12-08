import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import type { BiPanel, BiPlan, BiReport, BiReportCard } from "@nql/shared-types";
import { apiClient } from "@/lib/api-client";
import { ReportFilters, yearOptions } from "@/components/analytics-builder/askbi/report-filters";
import { ReportCanvas } from "@/components/analytics-builder/askbi/report-canvas";
import { buildOutlookBody, createOutlookDraft, getOutlookToken, prepareOutlookAuth } from "@/components/analytics-builder/askbi/outlook-draft";
import { panelScope, reportReady } from "@/components/analytics-builder/askbi/use-askbi";
import type { PanelResult } from "@/components/analytics-builder/askbi/use-askbi";
import { liftScenario, regionalContributions, reportScopeSpec, LIFT_QUESTION } from "@/components/analytics-builder/askbi/revenue-lift";

vi.mock("@azure/msal-browser", () => ({ createStandardPublicClientApplication: vi.fn(async () => ({ getAllAccounts: () => [], loginPopup: async () => ({ accessToken: "fixture-token" }) })) }));
vi.mock("html2canvas", () => ({ default: vi.fn(async () => ({ width: 800, height: 250, getContext: () => ({ getImageData: () => ({ data: new Uint8ClampedArray([255, 255, 255, 255, 0, 0, 0, 255]) }) }), toDataURL: () => "data:image/png;base64,cG5n" })) }));
vi.mock("jspdf", () => ({ jsPDF: class { addPage() {} addImage() {} output() { return "data:application/pdf;base64,cGRm"; } } }));
afterEach(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals(); });

const spec = { metrics: ["revenue"], dimensions: [], filters: [], viz: "kpi" as const, analysis: "basic" as const, datePreset: "custom" as const, dateFrom: "2026-10-01", dateTo: "2026-10-31", limit: 1, orderDirection: "desc" as const, window: 3, rankMethod: "rank" as const };
const plan: BiPlan = { version: 2, title: "CEO <Sales>", answerKind: "report", assumptions: [], reportFilter: { period: "month", year: 2026, month: 10, make: null }, panels: [
  { id: "revenue", title: "Revenue", kind: "kpi", daily: false, grain: null, section: "Key metrics", dateIntent: null, calculation: null, rationale: "Governed", spec },
  { id: "units", title: "Units sold", kind: "kpi", daily: false, grain: null, section: "Key metrics", dateIntent: null, calculation: null, rationale: "Governed", spec: { ...spec, metrics: ["units_sold"] } },
] };

// Report cards come from the pack via /bi/capabilities; these mirror automotive/analytics_builder.yaml.
const cards: BiReportCard[] = [
  { key: "ceo", label: "CEO", question: "Sales Report for CEO", title: "Sales Report for CEO", description: "", icon: "trend" },
  { key: "cfo", label: "CFO", question: "Financial Sales Briefing for CFO", title: "Financial Sales Briefing for CFO", description: "", icon: "wallet" },
  { key: "region", label: "Region & dealer", question: "Region & Dealer Performance", title: "Region & Dealer Performance", description: "", icon: "map" },
  { key: "team", label: "Sales team", question: "Sales Team Performance", title: "Sales Team Performance", description: "", icon: "people" },
  { key: "portfolio", label: "Vehicle portfolio", question: "Make & Model Comparison", title: "Make & Model Comparison", description: "", icon: "chart" },
  { key: "lift", label: "Revenue lift", question: LIFT_QUESTION, title: "Revenue Lift", description: "", icon: "target" },
];

it("shows the pack's report cards and puts the chosen question in the composer", async () => {
  const onExample = vi.fn();
  render(<ReportCanvas plan={null} results={{}} selected={null} onSelect={vi.fn()} onCommand={vi.fn()} onRetry={vi.fn()} onExample={onExample} busy={false} briefing={[]} liftPercent={10} onLiftPercent={vi.fn()} cards={cards} />);
  const starters = ["Sales Report for CEO", "Financial Sales Briefing for CFO", "Region & Dealer Performance", "Sales Team Performance", "Make & Model Comparison", "Revenue Lift"];
  for (const question of starters) expect(screen.getByRole("button", { name: new RegExp(question.replace(/[&]/g, "&")) })).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: /Sales Report for CEO/ }));
  expect(onExample).toHaveBeenCalledWith("Sales Report for CEO");
  await userEvent.click(screen.getByRole("button", { name: /Revenue Lift/ }));
  expect(onExample).toHaveBeenCalledWith(LIFT_QUESTION);
});

it("recalculates lift targets without changing actual revenue", () => {
  expect(liftScenario(108, 100, 10)?.target).toBeCloseTo(110);
  expect(liftScenario(108, 100, 10)?.gap).toBeCloseTo(-2);
  expect(liftScenario(108, 100, 20)?.target).toBeCloseTo(120);
  expect(liftScenario(108, 100, 20)?.gap).toBeCloseTo(-12);
  expect(liftScenario(108, 100, 20)?.actualLift).toBeCloseTo(8);
  expect(liftScenario(108, 0, 10)).toBeNull();
  expect(liftScenario(null, 100, 10)).toBeNull();
});

it("reconciles observed regional changes and rejects stale comparison results", () => {
  const currentRegion: BiPanel = { ...plan.panels[0]!, id: "leader-4", kind: "chart", title: "Revenue by region", spec: { ...spec, dimensions: ["region"], viz: "bar", limit: 100 } };
  const baselineRegion: BiPanel = { ...currentRegion, id: "revenue-lift-region-baseline", title: "Prior revenue by region", spec: { ...currentRegion.spec, dateFrom: "2026-09-01", dateTo: "2026-09-30" } };
  const baseline: BiPanel = { ...plan.panels[0]!, id: "revenue-lift-baseline", spec: { ...spec, dateFrom: "2026-09-01", dateTo: "2026-09-30" } };
  const liftPlan: BiPlan = { ...plan, panels: [{ ...plan.panels[0]!, id: "leader-1" }, baseline, currentRegion, baselineRegion] };
  expect(reportScopeSpec({ ...liftPlan, panels: [baseline, ...liftPlan.panels.filter(item => item.id !== baseline.id)] })?.dateFrom).toBe("2026-10-01");
  const result = (panel: BiPanel, rows: Array<Record<string, unknown>>) => ({ scope: panelScope(panel), result: { rows, meta: { valueColumn: "revenue", truncated: false } } }) as PanelResult;
  const results = {
    "leader-1": result(liftPlan.panels[0]!, [{ revenue: 108 }]),
    "revenue-lift-baseline": result(baseline, [{ revenue: 100 }]),
    "leader-4": result(currentRegion, [{ region: "West", revenue: 60 }, { region: "East", revenue: 48 }]),
    "revenue-lift-region-baseline": result(baselineRegion, [{ region: "West", revenue: 45 }, { region: "East", revenue: 55 }]),
  };
  expect(regionalContributions(liftPlan, results)?.rows.map(row => [row.name, row.delta])).toEqual([["West", 15], ["East", -7]]);
  const withResidual = { ...results, "leader-1": result(liftPlan.panels[0]!, [{ revenue: 110 }]) };
  expect(regionalContributions(liftPlan, withResidual)?.rows.at(-1)).toMatchObject({ name: "Other / reconciliation", delta: 2 });
  expect(regionalContributions(liftPlan, { ...results, "revenue-lift-region-baseline": { ...results["revenue-lift-region-baseline"], scope: "previous" } })).toBeNull();
});

it("submits one Monday-Sunday week and make selection without an LLM request", async () => {
  vi.spyOn(apiClient, "get").mockResolvedValue({ values: [{ value: "Tata" }] } as never);
  const onApply = vi.fn();
  render(<ReportFilters plan={plan} busy={false} onApply={onApply} />);
  await waitFor(() => expect(screen.getByRole("option", { name: "Tata" })).toBeInTheDocument());
  await userEvent.selectOptions(screen.getByLabelText("Period"), "week");
  fireEvent.change(screen.getByLabelText("Week starting Monday"), { target: { value: "2026-W45" } });
  await userEvent.selectOptions(screen.getByLabelText("Make"), "Tata");
  await userEvent.click(screen.getByRole("button", { name: "Apply filters" }));
  expect(onApply).toHaveBeenCalledWith({ period: "week", year: 2026, weekStart: "2026-11-02", make: "Tata", region: null });
});

it("labels an arbitrary AI date range without pretending it is a month", async () => {
  vi.spyOn(apiClient, "get").mockResolvedValue({ values: [] } as never);
  render(<ReportFilters plan={{ ...plan, reportFilter: null, panels: [{ ...plan.panels[0]!, spec: { ...spec, dateFrom: "2026-10-26", dateTo: "2026-11-01" } }] }} busy={false} onApply={vi.fn()} />);
  expect(screen.getByRole("option", { name: "Current range" })).toBeInTheDocument();
  expect(screen.getByText(/Current dates: 2026-10-26 to 2026-11-01/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Apply filters" })).toBeDisabled();
  await waitFor(() => expect(apiClient.get).toHaveBeenCalled());
});

it("offers the region filter whenever a panel breaks down by region, whatever its title", async () => {
  vi.spyOn(apiClient, "get").mockResolvedValue({ values: [] } as never);
  const { unmount } = render(<ReportFilters plan={{ ...plan, panels: [{ ...plan.panels[0]!, title: "Region and model mix" }] }} busy={false} onApply={vi.fn()} />);
  expect(screen.queryByLabelText("Region")).not.toBeInTheDocument();
  unmount();
  render(<ReportFilters plan={{ ...plan, panels: [{ ...plan.panels[0]!, title: "Renamed", spec: { ...spec, dimensions: ["region"] } }] }} busy={false} onApply={vi.fn()} />);
  expect(screen.getByLabelText("Region")).toBeInTheDocument();
});

it("lists only years that hold data, keeping the chosen year", () => {
  expect(yearOptions("2022-04-01", "2025-11-30")).toEqual([2025, 2024, 2023, 2022]);
  expect(yearOptions("2022-04-01", "2025-11-30", 2019)).toEqual([2025, 2024, 2023, 2022, 2019]);
  expect(yearOptions(null, "2025-11-30")).toHaveLength(10);
});

it("offers permitted region refinement on the region and dealer report", async () => {
  vi.spyOn(apiClient, "get").mockImplementation(async path => ({ values: [{ value: path.includes("region-options") ? "Mumbai" : "Tata" }] }) as never);
  const onApply = vi.fn();
  const regional = { ...plan, panels: [{ ...plan.panels[0]!, title: "Region and model mix", spec: { ...spec, dimensions: ["region", "model"] } }] };
  render(<ReportFilters plan={regional} busy={false} onApply={onApply} />);
  await waitFor(() => expect(screen.getByRole("option", { name: "Mumbai" })).toBeInTheDocument());
  await userEvent.selectOptions(screen.getByLabelText("Region"), "Mumbai");
  await userEvent.click(screen.getByRole("button", { name: "Apply filters" }));
  expect(onApply).toHaveBeenCalledWith(expect.objectContaining({ period: "month", region: "Mumbai" }));
});

it("keeps PDF and Outlook disabled for stale, incomplete or failed panels", () => {
  const current = Object.fromEntries(plan.panels.map(panel => [panel.id, { scope: panelScope(panel), result: { rows: [], meta: {} } }])) as unknown as Record<string, PanelResult>;
  expect(reportReady(plan, current)).toBe(true);
  expect(reportReady(plan, { ...current, units: { ...current.units, scope: "previous-scope" } })).toBe(false);
  expect(reportReady(plan, { ...current, units: { ...current.units, loading: true } })).toBe(false);
  expect(reportReady(plan, { ...current, units: { ...current.units, error: "timeout" } })).toBe(false);
});

it("uses completed KPI values and active scope in a complete escaped Outlook body", () => {
  const scoped: BiPlan = { ...plan, reportFilter: { period: "month", year: 2026, month: 10, make: "Tata" }, panels: [...plan.panels, { ...plan.panels[0]!, id: "regional", title: "Revenue by region", kind: "chart", spec: { ...spec, viz: "bar", dimensions: ["region"] } }] };
  const results = {
    revenue: { result: { rows: [{ revenue: 1234567.4 }], meta: { valueColumn: "revenue", metricFormat: "currency" } } },
    units: { result: { rows: [], meta: { valueColumn: "units_sold" } } },
    regional: { result: { rows: [{ region: "West", revenue: 120 }], columns: ["region", "revenue"], meta: { valueColumn: "revenue", metricFormat: "currency" } } },
  } as never;
  const body = buildOutlookBody(scoped, results, ["Revenue increased from verified data."], Array.from({ length: 4 }, (_, i) => ({ title: i === 0 ? "Revenue by region" : `Chart ${i + 1}`, cid: `chart-${i + 1}` })), "https://ask.example/analytics-builder?askbiReport=1");
  expect(body).toContain("CEO &lt;Sales&gt;");
  expect(body).toContain("2026-10-01 to 2026-10-31 · Tata");
  expect(body).toContain("₹12,34,567.4");
  expect(body).toContain("No data");
  expect(body).toContain("West");
  expect(body).toContain("₹120");
  expect(body).toContain("₹12.35 Lakh");
  expect(body).toContain("cid:chart-3");
  expect(body).toContain("cid:chart-4");
  expect(body).toContain("askbiReport=1");
});

it("creates only a reviewable Graph draft with inline chart and full PDF", async () => {
  vi.stubEnv("NEXT_PUBLIC_ASK_ME_OUTLOOK_CLIENT_ID", "client-id");
  vi.stubEnv("NEXT_PUBLIC_ASK_ME_OUTLOOK_TENANT_ID", "tenant-id");
  const chart: BiPanel = { ...plan.panels[0]!, id: "chart", title: "Revenue trend", kind: "chart", spec: { ...spec, viz: "line", analysis: "trend", dimensions: ["month"] } };
  const report: BiReport = { id: "report-id", revision: 2, title: plan.title, saved: true, warning: null, state: { plan: { ...plan, panels: [...plan.panels, chart] }, previous: null, pending: null, turns: [], usage: { llmCalls: 0, tokens: 0, usageComplete: true, elapsedMs: 1 } } };
  const results = Object.fromEntries(report.state.plan!.panels.map(panel => [panel.id, { scope: panelScope(panel), result: { rows: [{ [panel.spec.metrics[0]!]: 120 }], meta: { valueColumn: panel.spec.metrics[0] } } }])) as never;
  const root = document.createElement("div");
  root.innerHTML = '<div data-askbi-pdf>Report</div><div id="askbi-panel-chart" data-askbi-pdf>Chart</div>';
  const fetchDraft = vi.fn(async (..._args: [string, RequestInit]) => new Response(JSON.stringify({ id: "draft-id", webLink: "https://outlook.office.com/draft/1" }), { status: 201, headers: { "Content-Type": "application/json" } }));
  vi.stubGlobal("fetch", fetchDraft);
  const link = await createOutlookDraft(report, results, ["Verified briefing."], root, "West", "fixture-token");
  expect(link).toContain("/draft/1");
  expect(fetchDraft).toHaveBeenCalledTimes(3);
  const [url, options] = fetchDraft.mock.calls[0] as unknown as [string, RequestInit];
  expect(url).toBe("https://graph.microsoft.com/v1.0/me/messages");
  expect(options.method).toBe("POST");
  const message = JSON.parse(String(options.body));
  expect(message).not.toHaveProperty("toRecipients");
  expect(message.body.content).toContain("West");
  expect(message).not.toHaveProperty("attachments");
  const uploads = fetchDraft.mock.calls.slice(1).map(call => JSON.parse(String((call as unknown as [string, RequestInit])[1].body)));
  expect(uploads).toEqual(expect.arrayContaining([
    expect.objectContaining({ isInline: true, contentId: "askbi-chart-1", contentType: "image/png" }),
    expect.objectContaining({ isInline: false, name: "AskBI-report.pdf", contentType: "application/pdf" }),
  ]));
  expect(fetchDraft.mock.calls.every(call => !String(call[0]).includes("/send"))).toBe(true);
});

it("prepares the Outlook client before requesting delegated draft access", async () => {
  vi.stubEnv("NEXT_PUBLIC_ASK_ME_OUTLOOK_CLIENT_ID", "client-id");
  vi.stubEnv("NEXT_PUBLIC_ASK_ME_OUTLOOK_TENANT_ID", "tenant-id");
  await prepareOutlookAuth();
  expect(await getOutlookToken()).toBe("fixture-token");
});
