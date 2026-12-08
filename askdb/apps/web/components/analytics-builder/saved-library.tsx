"use client";

import * as Dialog from "@radix-ui/react-dialog";
import type { BiReport, SavedAnalysis } from "@nql/shared-types";
import { ArrowRight, FileBarChart2, Library, Loader2, PanelsTopLeft, Search, SlidersHorizontal, X } from "lucide-react";
import * as React from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useActiveIndustry } from "@/hooks/use-session";
import { apiClient } from "@/lib/api-client";
import { cn } from "@/lib/utils";

export type LibraryItem =
  | { kind: "analysis"; id: string; title: string; updatedAt?: string; analysis: SavedAnalysis }
  | { kind: "report"; id: string; title: string; panels: number }
  | { kind: "board" | "workspace"; id: string; title: string };

const KIND_LABEL: Record<LibraryItem["kind"], string> = {
  analysis: "Custom analysis",
  report: "Auto report",
  board: "Older dashboard",
  workspace: "Older workspace",
};
const TABS = [
  { id: "all", label: "All" },
  { id: "analysis", label: "Analyses" },
  { id: "report", label: "Reports" },
  { id: "older", label: "Older" },
] as const;

/** Every saved item of the builder in one searchable place: Custom analyses and Auto reports. */
export function SavedLibrary({ reports, onOpen }: { reports: boolean; onOpen: (item: LibraryItem) => void }) {
  const industry = useActiveIndustry();
  const [open, setOpen] = React.useState(false);
  const [query, setQuery] = React.useState("");
  const [tab, setTab] = React.useState<(typeof TABS)[number]["id"]>("all");
  const [library, setLibrary] = React.useState<{ isPending: boolean; data?: { items: LibraryItem[]; failed: boolean } }>({ isPending: true });
  const request = React.useRef(0);

  // Loaded each time the Library opens, so it always lists what was just saved.
  async function load() {
    const id = ++request.current;
    setLibrary((old) => ({ ...old, isPending: !old.data }));
    const data = await fetchLibrary();
    if (id === request.current) setLibrary({ isPending: false, data });
  }

  async function fetchLibrary(): Promise<{ items: LibraryItem[]; failed: boolean }> {
    const options = { industry };
    const [analyses, saved, boards, workspaces] = await Promise.allSettled([
      apiClient.get<SavedAnalysis[]>("/api/v1/analytics/analyses", options),
      reports ? apiClient.get<BiReport[]>("/api/v1/analytics/bi/reports", options) : Promise.resolve([]),
      reports ? apiClient.get<Array<{ id: string; title: string }>>("/api/v1/analytics/auto/boards", options) : Promise.resolve([]),
      reports ? apiClient.get<Array<{ id: string; plan: { title: string } }>>("/api/v1/analytics/workspaces", options) : Promise.resolve([]),
    ]);
    const items: LibraryItem[] = [];
    if (analyses.status === "fulfilled") {
      for (const a of analyses.value) items.push({ kind: "analysis", id: a.id, title: a.title, updatedAt: a.updatedAt, analysis: a });
    }
    if (saved.status === "fulfilled") {
      for (const r of saved.value) items.push({ kind: "report", id: r.id, title: r.title, panels: r.state.plan?.panels.length ?? 0 });
    }
    if (boards.status === "fulfilled") for (const b of boards.value) items.push({ kind: "board", id: b.id, title: b.title });
    if (workspaces.status === "fulfilled") for (const w of workspaces.value) items.push({ kind: "workspace", id: w.id, title: w.plan.title });
    return { items, failed: analyses.status === "rejected" };
  }
  const needle = query.trim().toLowerCase();
  const items = (library.data?.items ?? []).filter((item) => {
    const inTab = tab === "all" || (tab === "older" ? item.kind === "board" || item.kind === "workspace" : item.kind === tab);
    return inTab && (!needle || item.title.toLowerCase().includes(needle));
  });
  const counts = (library.data?.items ?? []).reduce<Record<string, number>>((acc, item) => {
    const key = item.kind === "board" || item.kind === "workspace" ? "older" : item.kind;
    acc[key] = (acc[key] ?? 0) + 1;
    acc.all = (acc.all ?? 0) + 1;
    return acc;
  }, {});

  return (
    <Dialog.Root
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (next) void load();
      }}
    >
      <Dialog.Trigger asChild>
        <Button type="button" variant="secondary" className="h-9">
          <Library className="size-4" />
          Library
        </Button>
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-black/40 backdrop-blur-[2px]" />
        <Dialog.Content className="fixed left-1/2 top-[10vh] z-50 flex max-h-[78vh] w-[min(44rem,calc(100vw-2rem))] -translate-x-1/2 flex-col overflow-hidden rounded-[var(--radius-card)] border border-border bg-surface-raised shadow-[var(--shadow-overlay)]">
          <div className="flex items-start justify-between gap-3 border-b border-border/70 px-5 py-4">
            <div>
              <Dialog.Title className="text-base font-semibold tracking-tight">Library</Dialog.Title>
              <Dialog.Description className="mt-0.5 text-xs text-muted-foreground">
                Your saved analyses{reports ? " and reports" : ""}. Opening one re-runs it on the latest data with your current access.
              </Dialog.Description>
            </div>
            <Dialog.Close className="rounded-lg p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:outline-ring" aria-label="Close library">
              <X className="size-4" />
            </Dialog.Close>
          </div>
          <div className="space-y-3 border-b border-border/70 px-5 py-3">
            <div className="relative">
              <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
              <Input autoFocus value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search by name…" className="h-10 pl-9" aria-label="Search the library" />
            </div>
            {reports ? (
              <div className="flex gap-1" role="tablist" aria-label="Library sections">
                {TABS.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    role="tab"
                    aria-selected={tab === item.id}
                    onClick={() => setTab(item.id)}
                    className={cn(
                      "rounded-full px-3 py-1 text-xs font-medium transition-colors",
                      tab === item.id ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:bg-muted hover:text-foreground",
                    )}
                  >
                    {item.label}
                    <span className="ml-1.5 tabular-nums opacity-70">{counts[item.id] ?? 0}</span>
                  </button>
                ))}
              </div>
            ) : null}
          </div>
          <div className="min-h-48 flex-1 overflow-y-auto p-2">
            {library.isPending ? (
              <p className="flex items-center justify-center gap-2 py-12 text-sm text-muted-foreground">
                <Loader2 className="size-4 animate-spin" /> Loading your library…
              </p>
            ) : library.data?.failed ? (
              <p role="alert" className="px-3 py-8 text-center text-sm text-muted-foreground">Saved analyses couldn&apos;t be loaded. Try again shortly.</p>
            ) : !items.length ? (
              <div className="px-3 py-12 text-center">
                <Library className="mx-auto size-8 text-muted-foreground/50" />
                <p className="mt-3 text-sm font-medium">{needle ? "Nothing matches that name" : "Nothing saved yet"}</p>
                <p className="mt-1 text-xs text-muted-foreground">{needle ? "Try a shorter search." : "Save an analysis or report and it appears here."}</p>
              </div>
            ) : (
              <ul className="space-y-1">
                {items.map((item) => {
                  const Icon = item.kind === "analysis" ? SlidersHorizontal : item.kind === "report" ? FileBarChart2 : PanelsTopLeft;
                  return (
                    <li key={`${item.kind}:${item.id}`}>
                      <button
                        type="button"
                        className="group flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left transition-colors hover:bg-muted/60 focus-visible:outline-ring"
                        onClick={() => {
                          setOpen(false);
                          onOpen(item);
                        }}
                      >
                        <span className={cn("flex size-9 shrink-0 items-center justify-center rounded-lg", item.kind === "report" ? "bg-ai/10 text-ai" : "bg-primary/10 text-primary")}>
                          <Icon className="size-4" />
                        </span>
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-sm font-medium">{item.title}</span>
                          <span className="block text-[11px] text-muted-foreground">
                            {KIND_LABEL[item.kind]}
                            {item.kind === "report" && item.panels ? ` · ${item.panels} panels` : ""}
                            {item.kind === "analysis" && item.updatedAt ? ` · updated ${new Date(item.updatedAt).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" })}` : ""}
                          </span>
                        </span>
                        <ArrowRight className="size-4 shrink-0 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100" />
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
