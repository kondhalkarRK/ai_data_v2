import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { ScheduleDialog, describeSchedule, parseRecipients } from "@/components/analytics-builder/askbi/schedule-dialog";
import { apiClient } from "@/lib/api-client";

afterEach(() => vi.restoreAllMocks());

const settings = { configured: true, allowedDomains: ["example.com"], maxRecipients: 20, timezone: "Asia/Kolkata" };
const schedule = {
  id: "s1", reportId: "r1", cadence: "weekly", weekday: 0, dayOfMonth: null, timeOfDay: "08:00", timezone: "Asia/Kolkata",
  recipients: ["cfo@example.com"], subject: "Scio · CEO", enabled: true, nextRunAt: "2026-12-14T02:30:00Z",
  lastRunAt: null, lastStatus: null, lastError: null,
};

it("parses and describes schedules", () => {
  expect(parseRecipients("a@x.com, b@x.com;\nA@x.com a@x.com")).toEqual(["a@x.com", "b@x.com", "A@x.com"]);
  expect(describeSchedule({ cadence: "weekly", weekday: 4, dayOfMonth: null, timeOfDay: "09:30", timezone: "Asia/Kolkata" })).toBe("Every Friday at 09:30 (Asia/Kolkata)");
  expect(describeSchedule({ cadence: "monthly", weekday: null, dayOfMonth: 1, timeOfDay: "07:00", timezone: "UTC" })).toBe("Monthly on day 1 at 07:00 (UTC)");
});

it("creates a weekly schedule for a saved report", async () => {
  vi.spyOn(apiClient, "get").mockImplementation(async (path: string) => (path.endsWith("delivery-settings") ? settings : []) as never);
  const post = vi.spyOn(apiClient, "post").mockResolvedValue(schedule as never);
  render(<ScheduleDialog reportId="r1" reportTitle="CEO" saved onSave={vi.fn()} />);
  await userEvent.click(screen.getByRole("button", { name: /Schedule/ }));
  expect(await screen.findByText(/Allowed domains: example.com/)).toBeInTheDocument();
  await userEvent.type(screen.getByPlaceholderText(/cfo@company.com/), "cfo@example.com");
  await userEvent.click(screen.getByRole("button", { name: /Create schedule/ }));
  expect(post).toHaveBeenCalledWith(
    "/api/v1/analytics/bi/reports/r1/schedules",
    expect.objectContaining({ cadence: "weekly", weekday: 0, timeOfDay: "08:00", recipients: ["cfo@example.com"], timezone: "Asia/Kolkata" }),
    expect.anything(),
  );
  expect(await screen.findByText("Every Monday at 08:00 (Asia/Kolkata)")).toBeInTheDocument();
});

it("explains when SMTP isn't configured or the report isn't saved", async () => {
  vi.spyOn(apiClient, "get").mockResolvedValue({ ...settings, configured: false } as never);
  render(<ScheduleDialog reportId="r1" reportTitle="CEO" saved={false} onSave={vi.fn()} />);
  await userEvent.click(screen.getByRole("button", { name: /Schedule/ }));
  expect(await screen.findByText(/isn't set up on this server/)).toBeInTheDocument();
  expect(screen.getByText(/Save the report first/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /Create schedule/ })).toBeDisabled();
});
