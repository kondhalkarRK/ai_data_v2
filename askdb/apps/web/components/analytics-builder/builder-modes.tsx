"use client";

import type { SemanticPackResponse } from "@nql/shared-types";
import { Sparkles, SlidersHorizontal } from "lucide-react";
import * as React from "react";

import { AnalyticsBuilderShell, type BuilderController } from "@/components/analytics-builder/analytics-builder-shell";
import { AskBI, type AskBIIncoming } from "@/components/analytics-builder/askbi/askbi";
import { SavedLibrary, type LibraryItem } from "@/components/analytics-builder/saved-library";
import { useActiveIndustry, useSession } from "@/hooks/use-session";
import { cn } from "@/lib/utils";

/** Renders the page header with the given top-right actions (mode switch, Library). */
type HeaderSlot = (actions: React.ReactNode) => React.ReactNode;

const plainHeader: HeaderSlot = (actions) => <div className="mb-4 flex justify-end gap-2">{actions}</div>;

/**
 * Analytics Builder: Custom Report (governed point-and-click) and, for automotive with
 * AskBI enabled, Auto Report. One Library holds everything saved in either mode.
 */
export function BuilderModes({ pack, header = plainHeader }: { pack: SemanticPackResponse; header?: HeaderSlot }) {
  const industry = useActiveIndustry();
  const { data: user } = useSession();
  const askbi = (process.env.NEXT_PUBLIC_ASK_ME_ASKBI_ENABLED ?? "false").toLowerCase() === "true";
  // Remount when identity or access changes so no result from another scope stays on screen.
  const scope = JSON.stringify([user?.id, user?.role, user?.regionAccess, industry]);
  if (industry === "automotive" && askbi) return <AutomotiveModes key={scope} pack={pack} header={header} />;
  return <CustomOnly key={scope} pack={pack} header={header} />;
}

function CustomOnly({ pack, header }: { pack: SemanticPackResponse; header: HeaderSlot }) {
  const builder = React.useRef<BuilderController | null>(null);
  return (
    <>
      {header(<SavedLibrary reports={false} onOpen={(item) => { if (item.kind === "analysis") builder.current?.open(item.analysis); }} />)}
      <AnalyticsBuilderShell pack={pack} controllerRef={builder} />
    </>
  );
}

const MODES = [
  { id: "custom" as const, label: "Custom Report", hint: "Pick governed metrics and fields", icon: SlidersHorizontal },
  { id: "auto" as const, label: "Auto Report · AskBI", hint: "Ask for a report in plain language", icon: Sparkles },
];

function AutomotiveModes({ pack, header }: { pack: SemanticPackResponse; header: HeaderSlot }) {
  const [mode, setMode] = React.useState<"custom" | "auto">("custom");
  const [visited, setVisited] = React.useState(false);
  // Something on its way into Auto Report; the nonce lets the same item be sent twice.
  const [incoming, setIncoming] = React.useState<AskBIIncoming | null>(null);
  const builder = React.useRef<BuilderController | null>(null);
  const requestedAuto = React.useSyncExternalStore(
    () => () => {},
    () => {
      const params = new URLSearchParams(window.location.search);
      return params.has("askbiReport") || params.get("mode") === "auto";
    },
    () => false,
  );
  const activeMode = requestedAuto && !visited ? "auto" : mode;
  const goAuto = React.useCallback((next: AskBIIncoming) => {
    setIncoming(next);
    setMode("auto");
    setVisited(true);
  }, []);
  const sendToReport = React.useCallback((analysisId: string) => goAuto({ kind: "analysis", id: analysisId, nonce: Date.now() }), [goAuto]);

  function openFromLibrary(item: LibraryItem) {
    if (item.kind === "analysis") {
      setMode("custom");
      setVisited(true);
      builder.current?.open(item.analysis);
      return;
    }
    goAuto({ kind: item.kind, id: item.id, title: item.title, nonce: Date.now() });
  }

  const actions = (
    <>
      <div role="group" aria-label="Analytics Builder mode" className="inline-flex rounded-full border border-border/70 bg-muted/40 p-0.5 shadow-inner">
        {MODES.map(({ id, label, hint, icon: Icon }) => {
          const active = activeMode === id;
          return (
            <button
              key={id}
              type="button"
              aria-pressed={active}
              title={hint}
              onClick={() => {
                setMode(id);
                setVisited(true);
              }}
              className={cn(
                "flex h-8 items-center gap-1.5 rounded-full px-3.5 text-xs font-semibold transition-all duration-200 focus-visible:outline-ring",
                active ? "bg-surface-raised text-foreground shadow-[var(--shadow-card)] ring-1 ring-border/60" : "text-muted-foreground hover:text-foreground",
              )}
            >
              <Icon aria-hidden="true" className={cn("size-3.5", active && (id === "auto" ? "text-ai" : "text-primary"))} />
              {label}
            </button>
          );
        })}
      </div>
      <SavedLibrary reports onOpen={openFromLibrary} />
    </>
  );

  return (
    <>
      {header(actions)}
      <div hidden={activeMode !== "custom"}>
        <AnalyticsBuilderShell pack={pack} onSendToReport={sendToReport} controllerRef={builder} />
      </div>
      {visited || requestedAuto ? (
        <div hidden={activeMode !== "auto"}>
          <AskBI incoming={incoming} />
        </div>
      ) : null}
    </>
  );
}
