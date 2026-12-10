"use client";

import * as React from "react";

import { ActionToolbar, type ActionKey } from "@/components/chat/action-toolbar";
import { ExecutionTimeline } from "@/components/chat/execution-timeline";
import { LiveStatus } from "@/components/chat/live-status";
import {
  failureKindFromCategory,
  ResponseErrorState,
} from "@/components/chat/response-error-state";
import { ExecutiveTakeaway, InsightSummary } from "@/components/chat/insight-summary";
import { ResponseTabs } from "@/components/chat/response-tabs";
import { ResultChart, type ChartKind } from "@/components/chat/result-chart";
import { SQLViewer } from "@/components/chat/sql-viewer";
import { SuggestedQuestions } from "@/components/chat/suggested-questions";
import { TrustIndicators } from "@/components/chat/trust-indicators";
import { formatChatCell } from "@/lib/format-chat-cell";
import type {
  AnswerConfidence,
  ChatMessage,
  InsightDepth,
  QueryPlanTrace,
  ResponseMeta,
  ResponseTab,
} from "@/components/chat/types";
import { cn } from "@/lib/utils";

const ROUTE_LABEL: Record<string, string> = {
  sql: "Answered from data",
  knowledge: "Documents",
  hybrid: "Data + reports",
};

const FRIENDLY_RECOVERY =
  "I want to be sure I give you the right numbers. Pick one of these, or rephrase with a metric (revenue, units sold), a brand or region, and a period.";

const RECOVERY_SUGGESTIONS = [
  "Revenue by month",
  "Top brands by revenue",
  "Units sold by state",
];

const CONFIDENCE_STYLE: Record<AnswerConfidence["level"], string> = {
  high: "border-emerald-300/70 bg-emerald-50 text-emerald-900 dark:border-emerald-700/60 dark:bg-emerald-950/40 dark:text-emerald-100",
  medium:
    "border-amber-300/70 bg-amber-50 text-amber-900 dark:border-amber-700/60 dark:bg-amber-950/40 dark:text-amber-100",
  needs_clarification:
    "border-border/70 bg-muted/40 text-muted-foreground",
};

export function ResponseCard({
  message,
  busy,
  onAsk,
  onRetry,
  onAction,
  className,
  initialTab = "table",
  detailsInInfo = false,
}: {
  message: ChatMessage;
  busy?: boolean;
  onAsk: (question: string) => void;
  onRetry?: () => void;
  onAction: (key: ActionKey, message: ChatMessage) => void;
  className?: string;
  /** Tab shown first; Classic never passes this, so it keeps opening on the table. */
  initialTab?: ResponseTab;
  detailsInInfo?: boolean;
}) {
  const [tab, setTab] = React.useState<ResponseTab>(initialTab);
  const [insightDepth, setInsightDepth] = React.useState<InsightDepth>("executive");
  const meta = message.meta;
  const route = message.route || meta?.route;

  React.useEffect(() => {
    if (route === "knowledge") {
      setTab("narration");
    }
  }, [route]);

  if (message.cancelled) {
    return (
      <ResponseErrorState
        kind="generic"
        title="Request cancelled"
        detail="The previous question was cancelled before a result was ready."
        onRetry={onRetry}
        className={className}
      />
    );
  }

  if (message.quotaNotice) {
    const [headline, ...lines] = message.quotaNotice.split("\n");
    return (
      <div
        role="status"
        className={cn(
          "space-y-2 rounded-2xl border border-warning/40 bg-warning/5 p-4 text-sm",
          className,
        )}
      >
        <p className="font-semibold text-foreground">{headline}</p>
        {lines.map((line) => (
          <p key={line} className="text-muted-foreground">
            {line}
          </p>
        ))}
      </div>
    );
  }

  if (message.failure || (message.error && !meta)) {
    const failure = message.failure;
    const kind = failureKindFromCategory(failure?.category);
    return (
      <ResponseErrorState
        kind={kind}
        title="Let's try that another way"
        detail={FRIENDLY_RECOVERY}
        suggestions={message.options?.length ? message.options : RECOVERY_SUGGESTIONS}
        onAsk={onAsk}
        onRetry={failure?.retryable !== false ? onRetry : undefined}
        className={className}
      />
    );
  }

  if (message.clarification && (!message.rows || message.rows.length === 0) && !message.sql) {
    return (
      <div
        className={cn(
          "space-y-3 rounded-[var(--radius-card)] border border-border/70 bg-card p-4 shadow-[var(--shadow-card)]",
          className,
        )}
      >
        <ResponseErrorState
          kind="ambiguous"
          title={message.clarificationTitle || "Did you mean…"}
          detail={message.clarification}
          suggestions={message.options}
          onAsk={onAsk}
        />
        {message.followups?.length ? (
          <SuggestedQuestions items={message.followups} disabled={busy} onSelect={onAsk} />
        ) : null}
      </div>
    );
  }

  if (!meta && !message.narrative && !message.sql && !message.rows?.length) {
    return (
      <div
        className={cn(
          "rounded-2xl border border-border/70 bg-background p-4 shadow-sm",
          className,
        )}
      >
        {message.status ? (
          <LiveStatus status={message.status} />
        ) : (
          <ExecutionTimeline progress={message.progress ?? undefined} />
        )}
        {!message.progress && !message.status ? (
          <p className="mt-2 text-sm text-muted-foreground">
            Working on your question… this can take up to a minute on the hosted API.
          </p>
        ) : null}
      </div>
    );
  }

  const zeroRows = Boolean(meta && meta.rowCount === 0 && message.sql && !meta.executionError);
  const execFailed = Boolean(meta?.executionError || meta?.validationStatus === "failed");
  const dqFailed = Boolean(meta?.dqFailed);
  const totalMs = message.latencyMs ?? meta?.executionTimeMs ?? 0;
  const answered = `${(totalMs / 1000).toFixed(1)}s`;

  return (
    <article
      className={cn(
        "overflow-hidden rounded-[var(--radius-card)] border border-border/70 bg-card shadow-[var(--shadow-card)]",
        className,
      )}
    >
      {!meta && (message.status || message.progress) ? (
        <div className="border-b border-border/60 px-4 py-3">
          {message.status ? (
            <LiveStatus status={message.status} />
          ) : (
            <ExecutionTimeline progress={message.progress ?? undefined} />
          )}
        </div>
      ) : null}

      <div className="space-y-3 px-4 py-4">
        {dqFailed ? (
          <ResponseErrorState
            kind="dq"
            title="Data quality note"
            detail="Underlying data failed a freshness/completeness check. Treat the numbers below with caution."
          />
        ) : null}

        {execFailed ? (
          <ResponseErrorState
            kind="execution"
            title="Let's try that another way"
            detail={FRIENDLY_RECOVERY}
            suggestions={
              meta?.alternateInterpretations?.length
                ? meta.alternateInterpretations.slice(0, 4)
                : RECOVERY_SUGGESTIONS
            }
            onAsk={onAsk}
            onRetry={onRetry}
          />
        ) : null}

        {zeroRows ? (
          <ResponseErrorState
            kind="zero_rows"
            title="No matching records"
            detail="The governed query ran successfully but returned zero rows. Try loosening a filter or widening the date range."
            sql={message.sql}
            suggestions={message.followups?.slice(0, 2)}
            onAsk={onAsk}
          />
        ) : null}

        {!detailsInInfo && route && ROUTE_LABEL[route] ? (
          <p className="text-[11px] font-medium text-muted-foreground">{ROUTE_LABEL[route]}</p>
        ) : null}

        {!detailsInInfo && meta && !execFailed ? <AnswerProvenance meta={meta} /> : null}

        {!detailsInInfo && meta ? (
          <TrustIndicators
            groundedOn={meta.groundedOn ?? []}
            ambiguityFlag={Boolean(meta.ambiguityFlag)}
            alternates={meta.alternateInterpretations}
            onClarify={onAsk}
          />
        ) : null}

        {!detailsInInfo && meta?.queryPlan ? <QueryPlanNote plan={meta.queryPlan} /> : null}

        {!detailsInInfo && meta && !meta.ambiguityFlag && meta.alternateInterpretations?.length ? (
          <div className="flex flex-wrap items-center gap-1.5 text-xs">
            <span className="font-medium text-muted-foreground">Did you mean:</span>
            {meta.alternateInterpretations.map((item) => (
              <button
                key={item}
                type="button"
                disabled={busy}
                className="rounded-full border border-border/70 px-2.5 py-1 text-foreground hover:bg-muted/50 disabled:opacity-50"
                onClick={() => onAsk(item)}
              >
                {item}
              </button>
            ))}
          </div>
        ) : null}

        {!detailsInInfo && !execFailed && !zeroRows && meta?.insights?.narration?.summary && tab !== "narration" ? (
          <ExecutiveTakeaway text={meta.insights.narration.summary} />
        ) : null}

        {!execFailed && (message.sql || message.rows?.length || meta) ? (
          <>
            <ResponseTabs value={tab} onChange={setTab} />
            <div className="min-h-[160px]">
              {tab === "table" ? (
                message.columns && message.rows ? (
                  <div className="data-table-wrap">
                    <table className="data-table">
                      <thead className="bg-muted/40">
                        <tr>
                          {message.columns.map((column) => (
                            <th
                              key={column}
                              className="px-3 py-2 font-medium text-muted-foreground"
                            >
                              {column}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {message.rows.slice(0, 100).map((row, index) => (
                          <tr key={index} className="border-t border-border/50">
                            {message.columns?.map((column) => (
                              <td key={column} className="px-3 py-2 font-mono">
                                {formatChatCell(row[column], column)}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <p className="py-8 text-center text-sm text-muted-foreground">No table rows.</p>
                )
              ) : null}

              {tab === "chart" ? (
                message.columns && message.rows && message.columns.length >= 2 ? (
                  <ResultChart
                    xKey={message.chart?.x ?? message.columns[0]!}
                    yKey={message.chart?.y ?? message.columns[1]!}
                    rows={message.chart?.points ?? message.rows}
                    columns={message.columns}
                    series={message.chart?.series}
                    initialType={chartKind(message.chart?.type)}
                    anomalies={message.chart?.anomalies ?? meta?.anomalies ?? []}
                  />
                ) : (
                  <p className="py-8 text-center text-sm text-muted-foreground">
                    Chart needs at least two columns in the result.
                  </p>
                )
              ) : null}

              {tab === "narration" ? (
                meta?.insights?.executive || message.narrative ? (
                  <div className="space-y-3">
                    <InsightSummary
                      executive={
                        meta?.insights?.executive ||
                        message.narrative ||
                        "Business summary will appear when the answer is ready."
                      }
                      analyst={
                        meta?.insights?.analyst ||
                        message.narrative ||
                        "Detailed analyst notes will appear when the answer is ready."
                      }
                      narration={meta?.insights?.narration}
                      depth={insightDepth}
                      onDepthChange={setInsightDepth}
                    />
                    <p className="text-[11px] text-muted-foreground">
                      {route === "knowledge"
                        ? "Findings from your documents."
                        : route === "hybrid"
                          ? "Findings from your data plus report evidence."
                          : "Every figure comes from the result above."}
                    </p>
                    {route && route !== "sql" && message.citations?.length ? (
                      <ul className="space-y-1 text-[11px] text-muted-foreground">
                        {message.citations.map((citation, index) => (
                          <li key={`${citation.locator}-${index}`}>
                            [{citation.locator}] {citation.title}
                            {citation.confidence != null
                              ? ` · ${Math.round(citation.confidence * 100)}%`
                              : ""}
                            {citation.untrusted ? " (untrusted web)" : ""}: {citation.snippet}
                          </li>
                        ))}
                      </ul>
                    ) : null}
                  </div>
                ) : (
                  <p className="py-8 text-center text-sm text-muted-foreground">
                    Narration is generating… switch back in a moment, or keep the Table view open.
                  </p>
                )
              ) : null}

              {tab === "sql" && message.sql && meta ? (
                <SQLViewer
                  sql={message.sql}
                  queryMeta={meta.queryMeta}
                  executionTimeMs={meta.executionTimeMs}
                  rowCount={meta.rowCount}
                  sourceDatabase={meta.sourceDatabase}
                  diff={message.sqlDiff}
                />
              ) : null}
              {tab === "sql" && message.sql && !meta ? (
                <pre className="overflow-auto rounded-xl bg-muted/40 p-3 font-mono text-[11px]">
                  {message.sql}
                </pre>
              ) : null}
            </div>
          </>
        ) : null}

        {/* Compact meta + actions row below the result */}
        {meta ? (
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-border/60 pt-3 text-[11px] text-muted-foreground">
            <span className="font-medium text-foreground">Answered in {answered}</span>
            <span>Rows: {meta.rowCount.toLocaleString()}</span>
            <details className="group">
              <summary className="cursor-pointer list-none font-medium text-foreground underline-offset-2 hover:underline [&::-webkit-details-marker]:hidden">
                Timing
              </summary>
              <div className="mt-2 w-full min-w-[240px]">
                <ExecutionTimeline
                  timings={meta.timings}
                  totalMs={totalMs || sumTimings(meta.timings)}
                />
              </div>
            </details>
            <div className="ml-auto">
              <ActionToolbar onAction={(key) => onAction(key, message)} />
            </div>
          </div>
        ) : (
          <div className="flex justify-end border-t border-border/60 pt-3">
            <ActionToolbar onAction={(key) => onAction(key, message)} />
          </div>
        )}

        {message.citations?.length && route === "sql" ? (
          <ul className="space-y-1 text-[11px] text-muted-foreground">
            {message.citations.map((citation, index) => (
              <li key={`${citation.locator}-${index}`}>
                [{citation.locator}] {citation.title}
                {citation.untrusted ? " (untrusted web)" : ""}: {citation.snippet}
              </li>
            ))}
          </ul>
        ) : null}

        {message.followups?.length ? (
          <SuggestedQuestions items={message.followups} disabled={busy} onSelect={onAsk} />
        ) : null}
      </div>
    </article>
  );
}

const METHOD_LABEL: Record<string, string> = {
  synonym: "synonym",
  fuzzy: "spelling match",
  alias: "short name",
  glossary: "business glossary",
};

function planSummary(plan: QueryPlanTrace): string[] {
  const structured = plan.structured;
  if (!structured) return [];
  const parts: string[] = [];
  const brand = Array.isArray(structured.brand) ? structured.brand.join(" vs ") : structured.brand;
  if (brand) parts.push(brand);
  if (structured.metric) parts.push(structured.metric.replaceAll("_", " "));
  const dims = (Array.isArray(structured.dimension) ? structured.dimension : [structured.dimension]).filter(
    Boolean,
  );
  if (dims.length) parts.push(`by ${dims.join(", ").replaceAll("_", " ")}`);
  for (const item of structured.filters) {
    if (item.column === "make") continue;
    parts.push(`${item.column.replaceAll("_", " ")}: ${item.values.join(", ")}`);
  }
  if (structured.year) parts.push(String(structured.year));
  return parts;
}

export function QueryPlanNote({ plan }: { plan: QueryPlanTrace }) {
  const summary = planSummary(plan);
  const mapped = (plan.resolved ?? []).filter(
    (item) => item.method !== "exact" && item.text.toLowerCase() !== item.canonical.toLowerCase(),
  );
  if (!plan.formula && !plan.joins?.length && !plan.filters?.length && !summary.length) return null;
  return (
    <div className="rounded-xl border border-border/60 bg-muted/15 px-3 py-2 text-xs text-muted-foreground">
      {summary.length ? (
        <p>
          <span className="font-medium text-foreground">Understood as:</span> {summary.join(" · ")}
        </p>
      ) : null}
      {mapped.length ? (
        <p>
          {mapped
            .map((item) => `“${item.text}” → ${item.canonical} (${METHOD_LABEL[item.method] ?? item.method})`)
            .join(" · ")}
        </p>
      ) : null}
      {plan.formula ? (
        <p>
          <span className="font-medium text-foreground">
            {(plan.metric || "Metric").replaceAll("_", " ")}
          </span>{" "}
          interpreted as {plan.formula}
        </p>
      ) : null}
      {plan.joins?.length ? <p>Joins: {plan.joins.join(" · ")}</p> : null}
      {plan.filters?.length ? <p>Filters: {plan.filters.join(", ")}</p> : null}
    </div>
  );
}

export function AnswerProvenance({ meta }: { meta: ResponseMeta }) {
  const confidence = meta.confidence;
  const corrections = meta.corrections ?? [];
  if (!confidence && !corrections.length && !meta.reinterpretedAs) return null;
  return (
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px]">
      {confidence ? (
        <span
          className={cn(
            "rounded-full border px-2 py-0.5 font-medium",
            CONFIDENCE_STYLE[confidence.level] ?? CONFIDENCE_STYLE.needs_clarification,
          )}
          title={confidence.reasons.join(" · ") || undefined}
        >
          {confidence.label}
        </span>
      ) : null}
      {corrections.length ? (
        <span className="text-muted-foreground">
          Spelling: {corrections.map((item) => `“${item.from}” → ${item.to}`).join(", ")}
        </span>
      ) : null}
      {meta.reinterpretedAs ? (
        <span className="text-muted-foreground">Interpreted as “{meta.reinterpretedAs}”</span>
      ) : null}
    </div>
  );
}

function chartKind(type: string | undefined): ChartKind {
  return type === "line" || type === "area" || type === "pie" || type === "scatter" ? type : "bar";
}

function sumTimings(timings: NonNullable<ChatMessage["meta"]>["timings"]): number {
  return (
    (timings.llmGenerationMs ?? 0) +
    (timings.semanticLookupMs ?? 0) +
    (timings.sqlValidationMs ?? 0) +
    (timings.sqlAutoRepairMs ?? 0) +
    (timings.executionMs ?? 0) +
    (timings.renderMs ?? 0)
  );
}
