import { describe, expect, it } from "vitest";

import { applyChatSseEvent, consumeSseBuffer } from "@/components/chat/sse";
import type { ChatMessage } from "@/components/chat/types";

describe("chat SSE batching", () => {
  it("applies each event type even when frames share one flush", () => {
    const raw =
      'event: progress\ndata: {"steps":[{"id":"understanding","label":"Understanding Question"}],"current":"understanding","currentLabel":"Understanding Question","completed":[]}\n\n' +
      'event: sql\ndata: {"sql":"SELECT 1","path":"template"}\n\n' +
      'event: rows\ndata: {"rows":[{"n":1}],"rowCount":1}\n\n' +
      'event: meta\ndata: {"groundedOn":["Semantic Layer"],"ambiguityFlag":false,"validationStatus":"passed","rowCount":1,"executionTimeMs":12,"sourceDatabase":"db","dataAsOf":null,"timings":{"llmGenerationMs":0,"semanticLookupMs":1,"sqlValidationMs":1,"executionMs":5,"renderMs":1},"queryMeta":{"tablesUsed":[],"metricsUsed":[],"dimensionsUsed":[],"joinPath":[],"filtersApplied":[],"dateRange":null},"insights":{"executive":"ok","analyst":"ok"},"anomalies":[],"alternateInterpretations":[]}\n\n' +
      'event: done\ndata: {"historyId":"h1","latencyMs":40,"conversationId":"c1"}\n\n';

    const { frames } = consumeSseBuffer(raw);
    expect(frames.map((f) => f.event)).toEqual([
      "progress",
      "sql",
      "rows",
      "meta",
      "done",
    ]);

    let message: ChatMessage = { id: "a1", role: "assistant", narrative: "" };
    for (const frame of frames) {
      // Simulate React batching: event name must be captured per frame.
      const eventName = frame.event;
      message = applyChatSseEvent(message, eventName, frame.data);
    }

    expect(message.sql).toContain("SELECT 1");
    expect(message.rows).toEqual([{ n: 1 }]);
    expect(message.meta?.insights.executive).toBe("ok");
    expect(message.historyId).toBe("h1");
    expect(message.latencyMs).toBe(40);
    expect(message.progress).toBeNull();
  });

  it("keeps the server's clarification title and kind instead of a generic error", () => {
    const message = applyChatSseEvent({ id: "a2", role: "assistant" }, "clarification", {
      kind: "unresolved",
      title: "Did you mean…",
      question: "I couldn't find “Ferari” in the sales data.",
      options: ["Ferrari sales by year", "Top brand by revenue"],
    });
    expect(message.clarificationTitle).toBe("Did you mean…");
    expect(message.clarificationKind).toBe("unresolved");
    expect(message.options).toHaveLength(2);
    expect(message.error).toBeUndefined();
  });

  it("passes comparison chart series through", () => {
    const message = applyChatSseEvent({ id: "a3", role: "assistant" }, "chart", {
      type: "line",
      x: "year",
      y: "mg_revenue",
      series: ["mg_revenue", "kia_revenue"],
      points: [{ year: 2024, mg_revenue: 1, kia_revenue: 2 }],
    });
    expect(message.chart?.series).toEqual(["mg_revenue", "kia_revenue"]);
  });
});

describe("chat live status line", () => {
  it("shows the latest step, keeps a trail without repeats, and clears when the answer arrives", () => {
    let message: ChatMessage = { id: "a2", role: "assistant", narrative: "" };
    message = applyChatSseEvent(message, "status", { phase: "understanding", text: "Reading your message…" });
    const started = message.status?.startedAt;
    message = applyChatSseEvent(message, "status", { phase: "understanding", text: "Reading your question…" });
    message = applyChatSseEvent(message, "status", { phase: "understanding", text: "Reading your question…" });
    message = applyChatSseEvent(message, "status", { phase: "fetching", text: "Running the query on your data…" });
    expect(message.status?.current.text).toBe("Running the query on your data…");
    expect(message.status?.startedAt).toBe(started);
    expect(message.status?.trail.map((line) => line.text)).toEqual([
      "Reading your message…",
      "Reading your question…",
      "Running the query on your data…",
    ]);
    message = applyChatSseEvent(message, "status", { phase: "x", text: "  " });
    expect(message.status?.trail).toHaveLength(3);
    message = applyChatSseEvent(message, "done", { historyId: "h2", latencyMs: 10 });
    expect(message.status).toBeNull();
  });
});
