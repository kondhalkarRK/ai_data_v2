"use client";

import type { AnalyticsAnalysisKind } from "@nql/shared-types";
import { BarChart3, Check, ChevronLeft, ChevronRight, ListOrdered, PieChart, Target, TrendingUp, Activity } from "lucide-react";
import * as React from "react";

import type { AnalysisCap } from "@/components/analytics-builder/recipe";
import { cn } from "@/lib/utils";

/** Catalog groups shown as a few plain-language families. */
const FAMILIES: Array<{ id: string; label: string; groups: string[]; icon: React.ComponentType<{ className?: string }> }> = [
  { id: "basics", label: "Basics", groups: ["Basics"], icon: BarChart3 },
  { id: "ranking", label: "Ranking", groups: ["Ranking"], icon: ListOrdered },
  { id: "distribution", label: "Distribution", groups: ["Distribution"], icon: PieChart },
  { id: "trends", label: "Trends", groups: ["Running", "Moving"], icon: Activity },
  { id: "growth", label: "Growth", groups: ["Growth"], icon: TrendingUp },
  { id: "variance", label: "Variance & targets", groups: ["Variance"], icon: Target },
];

function familyOf(group: string | undefined) {
  return FAMILIES.find((f) => group && f.groups.includes(group)) ?? FAMILIES[0]!;
}

/** Step 1: pick what to find out. One horizontal row of cards per family. */
export function AnalysisGallery({
  analyses,
  value,
  onSelect,
}: {
  analyses: AnalysisCap[];
  value: AnalyticsAnalysisKind;
  onSelect: (analysis: AnalysisCap) => void;
}) {
  const current = analyses.find((a) => a.id === value);
  const [family, setFamily] = React.useState(() => familyOf(current?.group).id);
  const row = React.useRef<HTMLDivElement>(null);
  const active = FAMILIES.find((f) => f.id === family) ?? FAMILIES[0]!;
  const items = analyses.filter((a) => active.groups.includes(a.group));
  const families = FAMILIES.filter((f) => analyses.some((a) => f.groups.includes(a.group)));

  return (
    <div>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <div role="tablist" aria-label="Analysis families" className="flex flex-wrap gap-1">
          {families.map((f) => {
            const Icon = f.icon;
            const selected = f.id === family;
            const holdsCurrent = familyOf(current?.group).id === f.id;
            return (
              <button
                key={f.id}
                type="button"
                role="tab"
                aria-selected={selected}
                className={cn(
                  "inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-xs font-medium transition-colors focus-visible:outline-ring",
                  selected
                    ? "border-foreground/80 bg-foreground text-background"
                    : "border-border/70 bg-background text-muted-foreground hover:border-border hover:text-foreground",
                )}
                onClick={() => setFamily(f.id)}
              >
                <Icon className="size-3.5" />
                {f.label}
                {holdsCurrent && !selected ? <span aria-hidden="true" className="size-1.5 rounded-full bg-primary" /> : null}
              </button>
            );
          })}
        </div>
        <div className="ml-auto hidden gap-1 sm:flex">
          {[
            { dir: -1, icon: ChevronLeft, label: "Scroll analyses left" },
            { dir: 1, icon: ChevronRight, label: "Scroll analyses right" },
          ].map(({ dir, icon: Icon, label }) => (
            <button
              key={dir}
              type="button"
              aria-label={label}
              className="flex size-7 items-center justify-center rounded-full border border-border/70 text-muted-foreground hover:text-foreground"
              onClick={() => row.current?.scrollBy({ left: dir * 320, behavior: "smooth" })}
            >
              <Icon className="size-3.5" />
            </button>
          ))}
        </div>
      </div>
      <div ref={row} role="radiogroup" aria-label={`${active.label} analyses`} className="mt-3 flex snap-x gap-2 overflow-x-auto pb-1">
        {items.map((item) => {
          const selected = item.id === value;
          const Icon = active.icon;
          return (
            <button
              key={item.id}
              type="button"
              role="radio"
              aria-checked={selected}
              title={`Needs: ${item.requirement}`}
              className={cn(
                "group relative flex w-60 shrink-0 snap-start items-start gap-2.5 rounded-xl border px-3 py-2.5 text-left transition-all duration-200 focus-visible:outline-ring",
                selected
                  ? "border-primary/60 bg-primary/[0.07] shadow-[var(--shadow-card)] ring-1 ring-primary/30"
                  : "border-border/70 bg-background hover:-translate-y-0.5 hover:border-primary/35 hover:shadow-[var(--shadow-card)]",
              )}
              onClick={() => onSelect(item)}
            >
              <span
                className={cn(
                  "flex size-8 shrink-0 items-center justify-center rounded-lg",
                  selected ? "bg-primary text-primary-foreground" : "bg-muted/70 text-muted-foreground group-hover:text-primary",
                )}
              >
                {selected ? <Check className="size-4" strokeWidth={3} /> : <Icon className="size-4" />}
              </span>
              <span className="min-w-0">
                <span className="block truncate text-[13px] font-semibold">{item.label}</span>
                <span className="line-clamp-2 text-[11px] leading-snug text-muted-foreground">{item.description}</span>
              </span>
            </button>
          );
        })}
      </div>
    </div>
  );
}
