import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ stream: vi.fn() }));
vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams() }));
vi.mock("@/hooks/use-session", () => ({ useActiveIndustry: () => "automotive", useSession: () => ({ data: { id: "document-test", fullName: "Test User" } }) }));
vi.mock("@/lib/api-client", () => ({
  apiClient: { stream: mocks.stream }, API_BASE_URL: "", ApiError: class extends Error {},
}));
import { useChatAsk } from "@/hooks/use-chat-ask";

const sse = (...frames: Array<[string, Record<string, unknown>]>) =>
  new Response(frames.map(([event, data]) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`).join(""));

beforeEach(() => mocks.stream.mockReset().mockImplementation(async () => sse()));

it("paints streamed frames and keeps the conversation id", async () => {
  mocks.stream.mockImplementation(async () =>
    sse(["stage", { stage: "accepted", historyId: "h1" }], ["token", { token: "Revenue rose. " }], ["done", { conversationId: "c1" }]),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  const { result } = renderHook(() => useChatAsk(), { wrapper });
  await act(async () => { await result.current.runAsk("revenue by month"); });
  expect(mocks.stream.mock.calls[0]![0]).toBe("/api/v1/chat/ask");
  expect(result.current.conversationId).toBe("c1");
  expect(result.current.messages.at(-1)?.narrative).toContain("Revenue rose.");
});

it("defaults documents off and snapshots the mode on each submitted question", async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  const { result } = renderHook(() => useChatAsk(), { wrapper });
  await act(async () => { await result.current.runAsk("How do I escalate a delayed delivery?"); });
  expect(mocks.stream.mock.calls[0]![1].useDocuments).toBe(false);
  act(() => result.current.setUseDocuments(true));
  await act(async () => { await result.current.runAsk("What does the policy say?"); });
  expect(mocks.stream.mock.calls[1]![1].useDocuments).toBe(true);
  expect(result.current.messages.filter(m => m.role === "user").map(m => m.documentsEnabled)).toEqual([false, true]);
  expect(mocks.stream.mock.calls[1]![2].signal).toBeInstanceOf(AbortSignal);
});
