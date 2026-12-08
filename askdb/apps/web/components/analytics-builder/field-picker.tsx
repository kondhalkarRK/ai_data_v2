"use client";

import { Check, Search } from "lucide-react";
import * as React from "react";

import { Input } from "@/components/ui/input";
import { prettyLabel } from "@/lib/analytics/helpers";
import { cn } from "@/lib/utils";
export function SearchBox({
  value,
  onChange,
  placeholder,
  autoFocus,
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
  autoFocus?: boolean;
}) {
  return (
    <div className="relative">
      <Search className="pointer-events-none absolute left-3 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
      <Input
        autoFocus={autoFocus}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder={placeholder}
        aria-label={placeholder}
        className="h-9 bg-background pl-8 text-xs"
      />
    </div>
  );
}

export interface PickerItem {
  id: string;
  label: string;
  detail?: string;
  keywords?: string[];
  /** Why it can't be picked with the current selection; null when it can. */
  reason?: string | null;
}

/**
 * Checklist picker for metrics and dimensions: what is chosen stays on top in pick order,
 * everything else is grouped, searchable and shown in full (the page scrolls, not the list).
 */
export function FieldPicker({
  kind,
  groups,
  selected,
  labels,
  onToggle,
  placeholder,
  note,
  compact,
  hideSelected,
}: {
  kind: "metric" | "dimension";
  /** In a popover the slot itself shows what is chosen. */
  hideSelected?: boolean;
  groups: Array<{ group: string; hint?: string; items: PickerItem[] }>;
  selected: string[];
  labels: Record<string, string>;
  onToggle: (id: string) => void;
  placeholder: string;
  note: string;
  /** Two-column tiles (dimensions) instead of rows with a description (metrics). */
  compact?: boolean;
}) {
  const [q, setQ] = React.useState("");
  const needle = q.trim().toLowerCase();
  const unavailable = groups.reduce((n, g) => n + g.items.filter((i) => i.reason).length, 0);
  return (
    <div className="space-y-3">
      <div hidden={hideSelected} className="min-h-[2rem] rounded-lg border border-dashed border-border/70 bg-muted/20 p-1.5">
        {selected.length ? (
          <div className="flex flex-wrap gap-1">
            {selected.map((id, index) => (
              <button
                key={id}
                type="button"
                title={`Remove ${labels[id] ?? prettyLabel(id)}`}
                className="inline-flex items-center gap-1.5 rounded-full border border-primary/30 bg-surface-raised py-0.5 pl-1 pr-2 text-[11px] font-medium shadow-sm hover:border-danger/40 hover:text-danger"
                onClick={() => onToggle(id)}
              >
                <span className="flex size-4 items-center justify-center rounded-full bg-primary text-[9px] font-bold text-primary-foreground">{index + 1}</span>
                {labels[id] ?? prettyLabel(id)}
                <span aria-hidden="true" className="text-muted-foreground">×</span>
              </button>
            ))}
          </div>
        ) : (
          <p className="px-1.5 py-0.5 text-[11px] text-muted-foreground">No {kind === "metric" ? "metric" : "dimension"} selected yet</p>
        )}
      </div>
      {note ? <p className="text-[11px] leading-snug text-muted-foreground">{note}</p> : null}
      <SearchBox value={q} onChange={setQ} placeholder={placeholder} autoFocus={hideSelected} />
      <div className="space-y-3">
        {groups.map(({ group, hint, items }) => {
          const visible = items.filter(
            (item) => !needle || [item.id, item.label, group, ...(item.keywords ?? [])].join(" ").toLowerCase().includes(needle),
          );
          if (!visible.length) return null;
          return (
            <div key={group}>
              <p className="mb-1 flex items-baseline justify-between gap-2 px-1">
                <span className="text-[10px] font-semibold uppercase tracking-[0.12em] text-muted-foreground">{group}</span>
                {hint ? <span className="truncate text-[10px] text-muted-foreground/80">{hint}</span> : null}
              </p>
              <div className={cn(compact ? "grid grid-cols-2 gap-1" : "space-y-0.5")}>
                {visible.map((item) => {
                  const order = selected.indexOf(item.id);
                  const active = order >= 0;
                  const disabled = Boolean(item.reason);
                  return (
                    <button
                      key={item.id}
                      type="button"
                      role="checkbox"
                      aria-checked={active}
                      aria-disabled={disabled}
                      title={item.reason ?? item.detail ?? item.label}
                      className={cn(
                        "flex w-full min-w-0 items-start gap-2 rounded-lg border text-left transition-colors focus-visible:outline-ring",
                        compact ? "px-2 py-1.5" : "px-2.5 py-2",
                        active ? "border-primary/40 bg-primary/[0.06]" : "border-transparent hover:border-border/70 hover:bg-muted/40",
                        disabled && "cursor-not-allowed opacity-50 hover:border-transparent hover:bg-transparent",
                      )}
                      onClick={() => {
                        if (!disabled) onToggle(item.id);
                      }}
                    >
                      <span
                        className={cn(
                          "mt-0.5 flex size-4 shrink-0 items-center justify-center rounded border text-[9px] font-bold",
                          active ? "border-primary bg-primary text-primary-foreground" : "border-border bg-background",
                        )}
                      >
                        {active ? (selected.length > 1 ? order + 1 : <Check className="size-3" strokeWidth={3} />) : null}
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className={cn("block truncate font-medium", compact ? "text-[12px]" : "text-[13px]")}>{item.label}</span>
                        {!compact && (item.reason || item.detail) ? (
                          <span className="line-clamp-1 text-[11px] text-muted-foreground">{item.reason ?? item.detail}</span>
                        ) : null}
                      </span>
                    </button>
                  );
                })}
              </div>
            </div>
          );
        })}
        {groups.every((g) => !g.items.some((item) => !needle || [item.id, item.label, g.group, ...(item.keywords ?? [])].join(" ").toLowerCase().includes(needle))) ? (
          <p className="px-1 text-[11px] text-muted-foreground">No matches for “{q}”.</p>
        ) : null}
      </div>
      {unavailable ? (
        <p className="text-[10px] text-muted-foreground">
          {unavailable} dimmed {unavailable === 1 ? "option doesn't" : "options don't"} fit the current selection; hover to see why.
        </p>
      ) : null}
    </div>
  );
}
