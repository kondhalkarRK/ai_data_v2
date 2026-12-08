"use client";

import * as Dialog from "@radix-ui/react-dialog";
import type { DeliverySettings, ReportDelivery, ReportSchedule } from "@nql/shared-types";
import { CalendarClock, CheckCircle2, Loader2, Mail, Send, Trash2, X, XCircle } from "lucide-react";
import * as React from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { apiClient, ApiError } from "@/lib/api-client";
import { cn } from "@/lib/utils";

const options = { industry: "automotive" as const };
const ROOT = "/api/v1/analytics/bi";
const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const failure = (cause: unknown) => (cause instanceof ApiError || cause instanceof Error ? cause.message : "The request failed.");

/** Split "a@x.com, b@x.com\nc@x.com" into addresses. */
export function parseRecipients(text: string): string[] {
  return [...new Set(text.split(/[\s,;]+/).map((item) => item.trim()).filter(Boolean))];
}

/** "Weekly · Monday 08:00 (Asia/Kolkata)" */
export function describeSchedule(schedule: Pick<ReportSchedule, "cadence" | "weekday" | "dayOfMonth" | "timeOfDay" | "timezone">): string {
  const when =
    schedule.cadence === "daily"
      ? "Every day"
      : schedule.cadence === "weekly"
        ? `Every ${WEEKDAYS[schedule.weekday ?? 0]}`
        : `Monthly on day ${schedule.dayOfMonth ?? 1}`;
  return `${when} at ${schedule.timeOfDay} (${schedule.timezone})`;
}

function when(iso: string | null): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

/** Email a saved report on a schedule. Each send runs it fresh with the owner's access. */
export function ScheduleDialog({ reportId, reportTitle, saved, onSave }: { reportId: string | null; reportTitle: string; saved: boolean; onSave: () => Promise<unknown> }) {
  const [open, setOpen] = React.useState(false);
  const [settings, setSettings] = React.useState<DeliverySettings | null>(null);
  const [schedules, setSchedules] = React.useState<ReportSchedule[]>([]);
  const [history, setHistory] = React.useState<Record<string, ReportDelivery[]>>({});
  const [error, setError] = React.useState("");
  const [notice, setNotice] = React.useState("");
  const [busy, setBusy] = React.useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = React.useState<string | null>(null);
  const [form, setForm] = React.useState({ cadence: "weekly" as ReportSchedule["cadence"], weekday: 0, dayOfMonth: 1, timeOfDay: "08:00", recipients: "", subject: "" });

  async function load() {
    if (!reportId) return;
    setError("");
    try {
      const [config, rows] = await Promise.all([
        apiClient.get<DeliverySettings>(`${ROOT}/delivery-settings`, options),
        saved ? apiClient.get<ReportSchedule[]>(`${ROOT}/reports/${reportId}/schedules`, options) : Promise.resolve([]),
      ]);
      setSettings(config);
      setSchedules(rows);
    } catch (cause) {
      setError(failure(cause));
    }
  }

  async function act(key: string, work: () => Promise<void>, done?: string) {
    setBusy(key);
    setError("");
    setNotice("");
    try {
      await work();
      if (done) setNotice(done);
    } catch (cause) {
      setError(failure(cause));
    } finally {
      setBusy(null);
    }
  }

  const recipients = parseRecipients(form.recipients);
  const canCreate = Boolean(settings?.configured && saved && recipients.length && /^\d{2}:\d{2}$/.test(form.timeOfDay));

  return (
    <Dialog.Root
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (next) void load();
      }}
    >
      <Dialog.Trigger asChild>
        <Button variant="secondary" disabled={!reportId}>
          <CalendarClock className="mr-1.5 size-4" />
          Schedule
        </Button>
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-black/40 backdrop-blur-[2px]" />
        <Dialog.Content className="fixed left-1/2 top-[6vh] z-50 flex max-h-[88vh] w-[min(40rem,calc(100vw-2rem))] -translate-x-1/2 flex-col overflow-hidden rounded-[var(--radius-card)] border border-border bg-surface-raised shadow-[var(--shadow-overlay)]">
          <div className="flex items-start justify-between gap-3 border-b border-border/70 px-5 py-4">
            <div>
              <Dialog.Title className="flex items-center gap-2 text-base font-semibold tracking-tight">
                <Mail className="size-4 text-primary" />
                Email this report on a schedule
              </Dialog.Title>
              <Dialog.Description className="mt-0.5 text-xs text-muted-foreground">
                “{reportTitle}” runs fresh at each send with your current data access. Relative periods such as last month move forward.
              </Dialog.Description>
            </div>
            <Dialog.Close className="rounded-lg p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:outline-ring" aria-label="Close">
              <X className="size-4" />
            </Dialog.Close>
          </div>

          <div className="flex-1 space-y-5 overflow-y-auto px-5 py-4">
            {settings && !settings.configured ? (
              <p role="alert" className="rounded-xl border border-warning/40 bg-warning/10 px-3 py-2 text-xs">
                Email delivery isn&apos;t set up on this server. An administrator needs to configure SMTP (SCHEDULED_DELIVERY_ENABLED, SMTP_HOST, SMTP_FROM).
              </p>
            ) : null}
            {!saved ? (
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-muted/30 px-3 py-2 text-xs">
                <span>Save the report first. Only saved reports can be scheduled.</span>
                <Button size="sm" variant="secondary" disabled={busy === "save"} onClick={() => void act("save", async () => { await onSave(); }, "Report saved. You can schedule it now.")}>
                  Save report
                </Button>
              </div>
            ) : null}
            {error ? <p role="alert" className="rounded-lg border border-danger/30 bg-danger/5 px-3 py-2 text-xs text-danger">{error}</p> : null}
            {notice ? <p role="status" className="rounded-lg border border-success/30 bg-success/5 px-3 py-2 text-xs text-success">{notice}</p> : null}

            <section aria-label="New schedule" className="space-y-3">
              <h3 className="text-[11px] font-semibold uppercase tracking-[0.14em] text-muted-foreground">New schedule</h3>
              <div className="inline-flex rounded-lg border border-border/60 bg-muted/30 p-0.5 text-xs" role="group" aria-label="How often">
                {(["daily", "weekly", "monthly"] as const).map((cadence) => (
                  <button
                    key={cadence}
                    type="button"
                    aria-pressed={form.cadence === cadence}
                    onClick={() => setForm((f) => ({ ...f, cadence }))}
                    className={cn("rounded-md px-3 py-1.5 font-medium capitalize", form.cadence === cadence ? "bg-background shadow-sm" : "text-muted-foreground hover:text-foreground")}
                  >
                    {cadence}
                  </button>
                ))}
              </div>
              <div className="grid gap-3 sm:grid-cols-2">
                {form.cadence === "weekly" ? (
                  <label className="text-xs text-muted-foreground">
                    Day
                    <select className="mt-1 block h-10 w-full rounded-[var(--radius-control)] border border-border bg-background px-2 text-sm text-foreground" value={form.weekday} onChange={(e) => setForm((f) => ({ ...f, weekday: Number(e.target.value) }))}>
                      {WEEKDAYS.map((day, index) => <option key={day} value={index}>{day}</option>)}
                    </select>
                  </label>
                ) : form.cadence === "monthly" ? (
                  <label className="text-xs text-muted-foreground">
                    Day of month
                    <select className="mt-1 block h-10 w-full rounded-[var(--radius-control)] border border-border bg-background px-2 text-sm text-foreground" value={form.dayOfMonth} onChange={(e) => setForm((f) => ({ ...f, dayOfMonth: Number(e.target.value) }))}>
                      {Array.from({ length: 28 }, (_, i) => i + 1).map((day) => <option key={day} value={day}>{day}</option>)}
                    </select>
                  </label>
                ) : null}
                <label className="text-xs text-muted-foreground">
                  Time ({settings?.timezone ?? "local"})
                  <Input type="time" className="mt-1 h-10" value={form.timeOfDay} onChange={(e) => setForm((f) => ({ ...f, timeOfDay: e.target.value }))} />
                </label>
              </div>
              <label className="block text-xs text-muted-foreground">
                Recipients
                <textarea
                  rows={2}
                  className="mt-1 block w-full rounded-[var(--radius-control)] border border-border bg-background p-2 text-sm text-foreground placeholder:text-muted-foreground/70"
                  placeholder="cfo@company.com, sales-leads@company.com"
                  value={form.recipients}
                  onChange={(e) => setForm((f) => ({ ...f, recipients: e.target.value }))}
                />
                <span className="mt-1 block text-[11px]">
                  {settings ? `Allowed domains: ${settings.allowedDomains.join(", ")} · up to ${settings.maxRecipients} people. Recipients must be authorised to see this data.` : ""}
                </span>
              </label>
              <label className="block text-xs text-muted-foreground">
                Subject (optional)
                <Input className="mt-1 h-10" maxLength={200} placeholder={`Scio · ${reportTitle}`} value={form.subject} onChange={(e) => setForm((f) => ({ ...f, subject: e.target.value }))} />
              </label>
              <Button
                disabled={!canCreate || busy === "create"}
                onClick={() =>
                  void act(
                    "create",
                    async () => {
                      const created = await apiClient.post<ReportSchedule>(`${ROOT}/reports/${reportId}/schedules`, {
                        cadence: form.cadence,
                        weekday: form.cadence === "weekly" ? form.weekday : null,
                        dayOfMonth: form.cadence === "monthly" ? form.dayOfMonth : null,
                        timeOfDay: form.timeOfDay,
                        timezone: settings?.timezone ?? "Asia/Kolkata",
                        recipients,
                        subject: form.subject.trim() || null,
                      }, options);
                      setSchedules((rows) => [...rows, created]);
                      setForm((f) => ({ ...f, recipients: "", subject: "" }));
                    },
                    "Schedule created.",
                  )
                }
              >
                {busy === "create" ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : <CalendarClock className="mr-1.5 size-4" />}
                Create schedule
              </Button>
            </section>

            <section aria-label="Schedules" className="space-y-2">
              <h3 className="text-[11px] font-semibold uppercase tracking-[0.14em] text-muted-foreground">Schedules for this report</h3>
              {!schedules.length ? (
                <p className="rounded-xl border border-dashed border-border/70 px-3 py-4 text-center text-xs text-muted-foreground">None yet.</p>
              ) : (
                <ul className="space-y-2">
                  {schedules.map((row) => (
                    <li key={row.id} className={cn("rounded-xl border px-3 py-2.5", row.enabled ? "border-border/70 bg-background" : "border-dashed border-border/70 bg-muted/20")}>
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div className="min-w-0">
                          <p className="text-sm font-medium">{describeSchedule(row)}</p>
                          <p className="truncate text-[11px] text-muted-foreground">To {row.recipients.join(", ")}</p>
                          <p className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
                            <span>{row.enabled ? `Next: ${when(row.nextRunAt)}` : "Paused"}</span>
                            {row.lastStatus ? (
                              <span className={cn("inline-flex items-center gap-1 font-medium", row.lastStatus === "sent" ? "text-success" : "text-danger")} title={row.lastError ?? undefined}>
                                {row.lastStatus === "sent" ? <CheckCircle2 className="size-3" /> : <XCircle className="size-3" />}
                                Last {row.lastStatus} {when(row.lastRunAt)}
                                {row.lastError ? ` · ${row.lastError}` : ""}
                              </span>
                            ) : null}
                          </p>
                        </div>
                        <div className="flex shrink-0 items-center gap-1">
                          <label className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                            <input
                              type="checkbox"
                              className="accent-primary"
                              checked={row.enabled}
                              disabled={busy === row.id}
                              onChange={(e) => void act(row.id, async () => {
                                const next = await apiClient.patch<ReportSchedule>(`${ROOT}/schedules/${row.id}`, { enabled: e.target.checked }, options);
                                setSchedules((rows) => rows.map((r) => (r.id === row.id ? next : r)));
                              })}
                            />
                            On
                          </label>
                          <Button
                            size="sm"
                            variant="ghost"
                            className="h-8"
                            disabled={!settings?.configured || busy === `send-${row.id}`}
                            title="Send it now to these recipients"
                            onClick={() => void act(`send-${row.id}`, async () => {
                              const sent = await apiClient.post<ReportDelivery>(`${ROOT}/schedules/${row.id}/send`, {}, options);
                              setHistory((h) => ({ ...h, [row.id]: [sent, ...(h[row.id] ?? [])] }));
                              const rows = await apiClient.get<ReportSchedule[]>(`${ROOT}/reports/${reportId}/schedules`, options);
                              setSchedules(rows);
                              if (sent.status !== "sent") throw new Error(sent.error ?? "The email could not be sent.");
                            }, "Sent.")}
                          >
                            {busy === `send-${row.id}` ? <Loader2 className="size-3.5 animate-spin" /> : <Send className="size-3.5" />}
                            Send now
                          </Button>
                          {confirmDelete === row.id ? (
                            <Button size="sm" variant="secondary" className="h-8 text-danger" onClick={() => void act(row.id, async () => {
                              await apiClient.delete(`${ROOT}/schedules/${row.id}`, options);
                              setSchedules((rows) => rows.filter((r) => r.id !== row.id));
                              setConfirmDelete(null);
                            }, "Schedule deleted.")}>
                              Confirm delete
                            </Button>
                          ) : (
                            <Button size="sm" variant="ghost" className="h-8" aria-label="Delete schedule" onClick={() => setConfirmDelete(row.id)}>
                              <Trash2 className="size-3.5" />
                            </Button>
                          )}
                        </div>
                      </div>
                      <details
                        className="mt-1.5 text-[11px]"
                        onToggle={(e) => {
                          if ((e.target as HTMLDetailsElement).open && !history[row.id]) {
                            void apiClient.get<ReportDelivery[]>(`${ROOT}/schedules/${row.id}/deliveries`, options).then(
                              (items) => setHistory((h) => ({ ...h, [row.id]: items })),
                              () => undefined,
                            );
                          }
                        }}
                      >
                        <summary className="cursor-pointer text-muted-foreground hover:text-foreground">Send history</summary>
                        <ul className="mt-1.5 space-y-1">
                          {(history[row.id] ?? []).map((item) => (
                            <li key={item.id} className="flex flex-wrap gap-2 text-muted-foreground">
                              <span className={item.status === "sent" ? "text-success" : "text-danger"}>{item.status}</span>
                              <span>{when(item.createdAt)}</span>
                              <span>{item.trigger === "manual" ? "sent now" : "scheduled"}</span>
                              {item.error ? <span>· {item.error}</span> : null}
                            </li>
                          ))}
                          {history[row.id] && !history[row.id]!.length ? <li className="text-muted-foreground">Nothing sent yet.</li> : null}
                        </ul>
                      </details>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
