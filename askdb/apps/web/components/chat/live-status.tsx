"use client";

import * as React from "react";
import { Check, ChevronDown, Sparkles } from "lucide-react";

import type { LiveStatus as LiveStatusState } from "@/components/chat/types";
import { cn } from "@/lib/utils";

const SHOW_TIMER_AFTER_MS = 5_000;
const SLOW_AFTER_MS = 15_000;

/**
 * One live line while an answer is worked on, like a "thinking" indicator: the text is what
 * the API is really doing (status events), never filler. A timer appears after 5 s, a
 * "taking longer" note after 15 s on the same step, and "Show steps" lists what happened.
 */
export function LiveStatus({ status, className }: { status: LiveStatusState; className?: string }) {
  const [now, setNow] = React.useState(() => Date.now());
  const [open, setOpen] = React.useState(false);

  React.useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, []);

  const elapsed = Math.max(0, now - status.startedAt);
  const onStep = Math.max(0, now - status.current.at);
  const done = status.trail.filter((line) => line.text !== status.current.text);

  return (
    <div className={cn("text-sm", className)}>
      <div role="status" aria-live="polite" className="flex items-center gap-2">
        <Sparkles className="size-4 shrink-0 text-ai motion-safe:animate-pulse" aria-hidden="true" />
        <span className="live-status-text font-medium text-foreground">{status.current.text}</span>
        {elapsed >= SHOW_TIMER_AFTER_MS ? (
          <span className="ml-auto shrink-0 tabular-nums text-xs text-muted-foreground" aria-hidden="true">
            {Math.floor(elapsed / 1000)}s
          </span>
        ) : null}
      </div>
      {onStep >= SLOW_AFTER_MS ? (
        <p className="mt-1 pl-6 text-xs text-muted-foreground">
          {status.current.phase === "understanding" || status.current.phase === "checking"
            ? "The AI is taking longer than usual. You can keep waiting or cancel."
            : "This step is taking longer than usual. You can keep waiting or cancel."}
        </p>
      ) : null}
      {done.length ? (
        <div className="mt-1.5 pl-6">
          <button
            type="button"
            onClick={() => setOpen((value) => !value)}
            aria-expanded={open}
            className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
          >
            {open ? "Hide steps" : "Show steps"}
            <ChevronDown className={cn("size-3 transition-transform", open && "rotate-180")} aria-hidden="true" />
          </button>
          {open ? (
            <ul className="mt-1.5 space-y-1">
              {done.map((line) => (
                <li key={line.text} className="flex items-start gap-1.5 text-xs text-muted-foreground">
                  <Check className="mt-0.5 size-3 shrink-0 text-success" aria-hidden="true" />
                  <span>{line.text.replace(/…$/, "")}</span>
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
