"use client";

import * as React from "react";
import * as Dialog from "@radix-ui/react-dialog";
import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { ChevronDown, MessageSquare, MoreHorizontal, Save, Share2, Undo2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { overlay } from "@/lib/surface";
import { useRegionAccess } from "@/hooks/use-session";
import { ConversationPanel } from "./conversation-panel";
import { ReportCanvas } from "./report-canvas";
import { ReportFilters } from "./report-filters";
import { ScheduleDialog } from "./schedule-dialog";
import { reportScopeSpec } from "./revenue-lift";
import { createOutlookDraft, getOutlookToken, outlookConfigured, prepareOutlookAuth } from "./outlook-draft";
import { createReportSnapshot, copyReportImage, downloadReportImages } from "./report-export";
import { reportReady, useAskBI } from "./use-askbi";

/** Something to open in Auto Report: a saved report, an older board or workspace, or a Custom analysis to add. */
export type AskBIIncoming = { kind: "analysis" | "report" | "board" | "workspace"; id: string; title?: string; nonce: number };

export function AskBI({ incoming = null }: { incoming?: AskBIIncoming | null } = {}) {
  const bi = useAskBI();
  const region = useRegionAccess();
  const [question, setQuestion] = React.useState("");
  const [drawer, setDrawer] = React.useState(false);
  const [sidebar, setSidebar] = React.useState(true);
  const [rename, setRename] = React.useState(false);
  const [title, setTitle] = React.useState("");
  const exportLock = React.useRef(false);
  const [imageBusy, setImageBusy] = React.useState(false);
  const [imageStatus, setImageStatus] = React.useState("");
  const [outlookBusy, setOutlookBusy] = React.useState(false);
  const [liftPercent, setLiftPercent] = React.useState(() => {
    if (typeof window === "undefined") return 10;
    const target = Number(new URLSearchParams(window.location.search).get("lift"));
    return [5, 10, 15, 20, 25, 30].includes(target) ? target : 10;
  });
  const [outlookReady, setOutlookReady] = React.useState(false);
  const [outlookError, setOutlookError] = React.useState("");
  const [draftLink, setDraftLink] = React.useState("");
  const reportRoot = React.useRef<HTMLDivElement>(null);
  const openedLink = React.useRef(false);
  const plan = bi.report?.state.plan ?? null;
  const scope = plan ? reportScopeSpec(plan) : null;
  const busy = Boolean(bi.status) || outlookBusy || imageBusy;
  const exportReady = reportReady(plan, bi.results);
  React.useEffect(() => {
    if (!outlookConfigured()) return;
    let active = true;
    void prepareOutlookAuth()
      .then(() => { if (active) setOutlookReady(true); })
      .catch(cause => { if (active) setOutlookError(cause instanceof Error ? cause.message : "Outlook could not connect."); });
    return () => { active = false; };
  }, []);
  React.useEffect(() => {
    if (openedLink.current || !bi.capability?.enabled) return;
    const id = new URLSearchParams(window.location.search).get("askbiReport");
    if (!id) { openedLink.current = true; return; }
    const item = bi.saved.find(candidate => !candidate.source && candidate.id === id);
    if (item) { openedLink.current = true; void bi.open(item); }
  }, [bi]);
  // From the Library or "Add to report": a Custom analysis is appended to the open report
  // (or starts one); saved reports and older boards/workspaces open as they are.
  const handledIncoming = React.useRef<number | null>(null);
  React.useEffect(() => {
    if (!incoming || handledIncoming.current === incoming.nonce || !bi.capability?.enabled || bi.status) return;
    handledIncoming.current = incoming.nonce;
    if (incoming.kind === "analysis" && bi.report?.state.plan) void bi.command("add_analysis", "", incoming.id, null);
    else void bi.open({ id: incoming.id, title: incoming.title ?? "", source: incoming.kind === "report" ? undefined : incoming.kind });
  }, [incoming, bi]);
  async function draftInOutlook() {
    if (!bi.report || !plan || !reportRoot.current || !exportReady || exportLock.current || !outlookReady) return;
    exportLock.current = true;
    setOutlookBusy(true); setOutlookError(""); setDraftLink("");
    try {
      const snapshot = createReportSnapshot(bi.report, bi.results, bi.briefing, reportRoot.current, region.label, liftPercent);
      const token = await getOutlookToken();
      const saved = bi.report.saved ? bi.report : await bi.command("save");
      if (!saved?.saved) throw new Error("The report could not be saved. Try Save report, then retry the Outlook draft.");
      setDraftLink(await createOutlookDraft(saved, bi.results, bi.briefing, reportRoot.current, region.label, token, liftPercent, snapshot));
    } catch (cause) { setOutlookError(cause instanceof Error ? cause.message : "Outlook could not create the draft."); }
    finally { exportLock.current = false; setOutlookBusy(false); }
  }
  async function exportImage(action: "copy" | "download") {
    if (!bi.report || !reportRoot.current || !exportReady || exportLock.current) return;
    exportLock.current = true; setImageBusy(true); setImageStatus(""); setOutlookError("");
    try {
      const snapshot = createReportSnapshot(bi.report, bi.results, bi.briefing, reportRoot.current, region.label, liftPercent);
      if (action === "copy") { await copyReportImage(snapshot); setImageStatus("Report image copied. Paste into Outlook as a picture; its text is not editable."); }
      else { const count = await downloadReportImages(snapshot); setImageStatus(`${count} report image(s) downloaded${count > 1 ? " in one ZIP file" : ""}. Insert all numbered images in order to include the full report.`); }
    } catch (cause) { setOutlookError(cause instanceof Error ? cause.message : "Image export failed. Use Download images or Export PDF."); }
    finally { exportLock.current = false; setImageBusy(false); }
  }
  function exportPdf() {
    const root = document.documentElement;
    const originalTheme = root.className;
    root.classList.remove("dark", "theme-ai");
    root.classList.add("light");
    window.addEventListener("afterprint", () => { root.className = originalTheme; }, { once: true });
    requestAnimationFrame(() => requestAnimationFrame(() => window.print()));
  }
  function manualEmail() {
    if (!plan) return;
    const subject = encodeURIComponent(`Scio · ${plan.title}`);
    const body = encodeURIComponent(`Scio report: ${plan.title}\nPeriod: ${scope?.dateFrom} to ${scope?.dateTo}\nMake: ${plan.reportFilter?.make ?? "All makes"}\nRegion filter: ${plan.reportFilter?.region ?? "All permitted regions"}\nRegion access: ${region.label}${plan.panels.some(panel => panel.id === "revenue-lift-baseline") ? `\nRevenue lift target: ${liftPercent}%` : ""}\n\nAttach the PDF exported from AskBI before sending. Recipients must be authorized for the data.`);
    window.location.href = `mailto:?subject=${subject}&body=${body}`;
  }
  const focusPanel =(id: string) => { bi.setSelected(id); setDrawer(false); document.getElementById(`askbi-panel-${id}`)?.scrollIntoView({ block: "nearest" }); };
  const chooseExample = (text: string) => { setQuestion(text); setSidebar(true); if (window.innerWidth < 1024) setDrawer(true); };
  function ask() { if (!question.trim() || busy) return; void bi.command("ask", question.trim()); setQuestion(""); setSidebar(false); setDrawer(false); }
  const chat = <ConversationPanel turns={bi.turns} question={question} setQuestion={setQuestion} selectedTitle={plan?.panels.find(panel => panel.id === bi.selected)?.title}
    status={bi.status} onAsk={ask} onStop={bi.stop} onWholeReport={() => bi.setSelected(null)} onRetry={() => { if (!outlookBusy) void bi.command("ask", "", undefined, bi.selected, true); }} onFocus={focusPanel} disabled={!bi.capability?.enabled || outlookBusy || imageBusy} />;

  if (bi.capabilityError || (bi.capability && !bi.capability.enabled)) return <section className="rounded-xl border border-border bg-surface-raised p-6" role="alert"><h2 className="font-semibold">AskBI is not available on this API</h2><p className="mt-2 text-sm text-muted-foreground">{bi.capabilityError || "This frontend includes AskBI, but the API feature is disabled for the active industry. Custom Report remains available."}</p><details className="mt-4 text-xs"><summary>Deployment details</summary><p className="mt-2">Frontend: askbi-v2. API requires ASK_ME_ASKBI_ENABLED=true and migration 0014_bi_reports. Restart the API; rebuild the frontend after changing its public flag.</p></details></section>;
  if (!bi.capability) return <p role="status" className="p-6 text-sm text-muted-foreground">Checking reporting capabilities…</p>;
  return <div className="space-y-5">
    <header className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-card)] border border-border/70 bg-surface-raised px-3 py-2 shadow-[var(--shadow-card)]">
      <p className="flex min-w-0 items-center gap-2 text-xs text-muted-foreground">
        {bi.report ? <>
          <span className={`inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[11px] font-semibold ${bi.report.saved ? "bg-success/15 text-success" : "bg-warning/15 text-warning"}`}><span className="size-1.5 rounded-full bg-current" />{bi.report.saved ? "Saved" : "Draft"}</span>
          <span>Revision {bi.report.revision}{bi.report.saved ? "" : " · save to keep it in your Library"}</span>
        </> : <span>Ask a question, then explore a governed report</span>}
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="secondary" disabled={!plan || busy} onClick={() => void bi.command("save")}><Save className="mr-1.5 size-4" />Save</Button>
        <Button variant="ghost" disabled={!bi.report?.state.previous || busy} onClick={() => void bi.command("undo")}><Undo2 className="mr-1.5 size-4" />Undo</Button>
        {plan && <DropdownMenu.Root>
          <DropdownMenu.Trigger asChild><Button variant="secondary" disabled={!exportReady || busy}><Share2 className="mr-1.5 size-4" />Share<ChevronDown className="ml-1 size-3.5" /></Button></DropdownMenu.Trigger>
          <DropdownMenu.Portal><DropdownMenu.Content align="end" sideOffset={4} className={overlay.dropdown}>
            <DropdownMenu.Item className={overlay.menuItem} onSelect={exportPdf}>Export PDF <span className="ml-2 text-[11px] text-muted-foreground">Save as PDF in the print dialog</span></DropdownMenu.Item>
            <DropdownMenu.Item className={overlay.menuItem} onSelect={() => void exportImage("copy")}>Copy report image</DropdownMenu.Item>
            <DropdownMenu.Item className={overlay.menuItem} onSelect={() => void exportImage("download")}>Download images</DropdownMenu.Item>
            <DropdownMenu.Separator className="my-1 h-px bg-border" />
            {outlookConfigured() && <DropdownMenu.Item className={overlay.menuItem} disabled={!outlookReady} onSelect={() => void draftInOutlook()}>{outlookBusy ? "Creating draft…" : outlookReady ? "Create Outlook draft" : "Connecting Outlook…"}</DropdownMenu.Item>}
            <DropdownMenu.Item className={overlay.menuItem} onSelect={manualEmail}>Manual email draft <span className="ml-2 text-[11px] text-muted-foreground">attach the PDF yourself</span></DropdownMenu.Item>
            {!outlookConfigured() && <p className="max-w-64 px-2 pb-1 pt-1.5 text-[10px] leading-snug text-muted-foreground">Outlook drafts with charts need a Microsoft Entra connection.</p>}
          </DropdownMenu.Content></DropdownMenu.Portal>
        </DropdownMenu.Root>}
        {plan && <ScheduleDialog reportId={bi.report?.id ?? null} reportTitle={plan.title} saved={Boolean(bi.report?.saved)} onSave={() => bi.command("save")} />}
        <DropdownMenu.Root>
          <DropdownMenu.Trigger asChild><Button variant="ghost" aria-label="More report actions" disabled={busy}><MoreHorizontal className="size-4" /></Button></DropdownMenu.Trigger>
          <DropdownMenu.Portal><DropdownMenu.Content align="end" sideOffset={4} className={overlay.dropdown}>
            <DropdownMenu.Item className={overlay.menuItem} disabled={!plan} onSelect={() => void bi.command("refresh")}>Refresh data</DropdownMenu.Item>
            <DropdownMenu.Item className={overlay.menuItem} disabled={!plan} onSelect={() => { setTitle(plan?.title ?? ""); setRename(true); }}>Rename</DropdownMenu.Item>
            <DropdownMenu.Item className={overlay.menuItem} onSelect={() => { bi.reset(); setQuestion(""); setLiftPercent(10); setSidebar(true); }}>New report</DropdownMenu.Item>
          </DropdownMenu.Content></DropdownMenu.Portal>
        </DropdownMenu.Root>
        <Button variant="secondary" className="hidden lg:inline-flex" onClick={() => setSidebar(!sidebar)} aria-pressed={sidebar}><MessageSquare className="mr-2 size-4" />{sidebar ? "Hide chat" : "AskBI"}</Button>
        <Button variant="secondary" className="lg:hidden" onClick={() => setDrawer(true)}><MessageSquare className="mr-2 size-4" />AskBI</Button>
      </div>
    </header>
    {rename && <form className="flex gap-2" onSubmit={event => { event.preventDefault(); if (busy) return; void bi.command("rename", "", title); setRename(false); }}><label className="sr-only" htmlFor="askbi-title">Report title</label><input id="askbi-title" className="min-w-0 flex-1 rounded-lg border border-input bg-background p-2 text-sm" value={title} onChange={event => setTitle(event.target.value)} maxLength={160} disabled={busy} /><Button disabled={busy || !title.trim()}>Apply title</Button><Button type="button" variant="ghost" onClick={() => setRename(false)}>Cancel</Button></form>}
    {bi.error && <p role="alert" className="rounded-lg border border-destructive/30 p-3 text-sm text-destructive">{bi.error}</p>}
    {outlookError && <p role="alert" className="rounded-lg border border-destructive/30 p-3 text-sm text-destructive">{outlookError}</p>}
    {imageStatus && <p role="status" className="text-sm text-muted-foreground">{imageStatus}</p>}
    {draftLink && <p role="status" className="text-sm">Outlook draft created for your review. <a className="text-primary underline" href={draftLink} target="_blank" rel="noopener noreferrer">Open draft</a>. Review recipients before sending.</p>}
    {bi.report?.warning && <p className="text-sm text-muted-foreground">{bi.report.warning}</p>}
    {plan && <ReportFilters key={JSON.stringify(plan.reportFilter ?? scope?.dateFrom)} plan={plan} busy={Boolean(bi.status) || outlookBusy || imageBusy} hideRegionFilter={region.hideRegionFilter} onApply={selection => void bi.command("filter", "", undefined, undefined, false, selection)} />}
    <div className={`grid items-start gap-5 ${sidebar ? "lg:grid-cols-[minmax(0,1fr)_340px] xl:grid-cols-[minmax(0,1fr)_360px]" : ""}`}>
      <div className="min-w-0"><div ref={reportRoot} className="askbi-printable"><ReportCanvas plan={plan} results={bi.results} selected={bi.selected} onSelect={id => { bi.setSelected(id); setSidebar(true); }} onCommand={(...args) => void bi.command(...args)} onRetry={id => { const panel = plan?.panels.find(p => p.id === id); if (panel) void bi.retryPanel(panel); }} onExample={chooseExample} busy={Boolean(bi.status) || outlookBusy || imageBusy} briefing={bi.briefing} scopeLabel={region.label} question={bi.turns.find(turn => turn.question)?.question} liftPercent={liftPercent} onLiftPercent={value => { if (!busy) setLiftPercent(value); }} cards={bi.capability?.reports ?? []} onCrossFilter={(panelId, _domain, value) => { if (!busy) void bi.command("cross_filter", "", value ?? "", panelId); }} /></div></div>
      {sidebar && <aside className="sticky top-4 hidden h-[calc(100dvh-23rem)] min-h-[26rem] max-h-[48rem] overflow-hidden rounded-2xl border border-border bg-surface-raised lg:block" aria-label="Report assistant">{chat}</aside>}
    </div>
    <Dialog.Root open={drawer} onOpenChange={setDrawer}><Dialog.Portal><Dialog.Overlay className="fixed inset-0 z-50 bg-black/40" /><Dialog.Content className="fixed inset-y-0 right-0 z-50 w-full max-w-md border-l border-border bg-background shadow-lg"><Dialog.Title className="sr-only">AskBI report assistant</Dialog.Title><Dialog.Description className="sr-only">Ask a question about this report or refine a selected chart.</Dialog.Description><Dialog.Close className="absolute right-3 top-3 z-10 rounded p-1 focus-visible:outline-ring" aria-label="Close conversation"><X className="size-4" /></Dialog.Close>{chat}</Dialog.Content></Dialog.Portal></Dialog.Root>
    <details className="text-xs text-muted-foreground"><summary className="cursor-pointer">Processing and deployment details</summary><p className="mt-2">Frontend askbi-v2 · API {bi.capability.engine} · schema {bi.capability.schemaVersion} · {bi.capability.migration}</p>{bi.saveError && <p className="mt-2">{bi.saveError}</p>}{bi.report && <p className="mt-2">Last turn: {Math.round(bi.report.state.usage.elapsedMs)} ms · {bi.report.state.usage.llmCalls} AI calls · {bi.report.state.usage.tokens} recorded tokens{bi.report.state.usage.usageComplete ? "" : " (usage incomplete)"}</p>}{bi.narrationUsage && <p>Narration: {bi.narrationUsage.llmCalls} AI calls · {bi.narrationUsage.tokens} recorded tokens</p>}{plan?.panels.map(panel => <p key={panel.id}>{panel.title}: {bi.results[panel.id]?.queryCount ?? "—"} database calls · {Math.round(bi.results[panel.id]?.elapsedMs ?? 0)} ms</p>)}</details>
  </div>;
}
