"use client";

import * as Popover from "@radix-ui/react-popover";
import { ChevronDown } from "lucide-react";
import * as React from "react";

import { cn } from "@/lib/utils";

/**
 * One field of the recipe bar: a labelled button showing the current choice that opens
 * its picker in a popover. "Next" marks the first required field still empty.
 */
export function RecipeSlot({
  label,
  value,
  placeholder,
  required,
  next,
  open,
  onOpenChange,
  width = "w-[22rem]",
  icon: Icon,
  children,
}: {
  label: string;
  value: string;
  placeholder: string;
  required?: boolean;
  next?: boolean;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  width?: string;
  icon?: React.ComponentType<{ className?: string }>;
  children: React.ReactNode;
}) {
  const filled = Boolean(value);
  return (
    <Popover.Root open={open} onOpenChange={onOpenChange}>
      <Popover.Trigger asChild>
        <button
          type="button"
          aria-label={`${label}: ${value || placeholder}`}
          className={cn(
            "group relative flex h-12 min-w-[8.5rem] max-w-[16rem] flex-col items-start justify-center rounded-xl border px-3 text-left transition-all duration-200 focus-visible:outline-ring",
            filled
              ? "border-border/80 bg-background hover:border-primary/40"
              : required
                ? "border-dashed border-primary/45 bg-primary/[0.03] hover:bg-primary/[0.06]"
                : "border-dashed border-border bg-background/60 hover:border-border hover:bg-background",
            next && "ring-2 ring-primary/40 ring-offset-1 ring-offset-surface-raised",
            open && "border-primary/60 shadow-[var(--shadow-card)]",
          )}
        >
          {next ? (
            <span className="absolute -top-2 right-2 rounded-full bg-primary px-1.5 py-px text-[9px] font-bold uppercase tracking-wide text-primary-foreground shadow-sm">
              Next
            </span>
          ) : null}
          <span className="flex items-center gap-1 text-[10px] font-semibold uppercase tracking-[0.1em] text-muted-foreground">
            {Icon ? <Icon className="size-3" /> : null}
            {label}
            {required ? null : <span className="font-normal normal-case tracking-normal text-muted-foreground/70">· optional</span>}
          </span>
          <span className="flex w-full items-center gap-1">
            <span className={cn("truncate text-[13px] font-medium", filled ? "text-foreground" : "text-muted-foreground")}>
              {value || placeholder}
            </span>
            <ChevronDown className={cn("ml-auto size-3.5 shrink-0 text-muted-foreground transition-transform", open && "rotate-180")} />
          </span>
        </button>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          align="start"
          sideOffset={8}
          collisionPadding={12}
          className={cn(
            "z-50 max-h-[min(30rem,var(--radix-popover-content-available-height))] max-w-[calc(100vw-24px)] overflow-y-auto rounded-xl border border-border/70 bg-surface-raised p-3 shadow-[var(--shadow-overlay)] animate-[fade-in_140ms_ease-out]",
            width,
          )}
        >
          {children}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}

/** A thin arrow between recipe fields, so the bar reads as one sentence. */
export function RecipeJoin({ children }: { children?: React.ReactNode }) {
  return <span className="hidden self-center text-[11px] font-medium text-muted-foreground/70 md:inline">{children ?? "→"}</span>;
}
