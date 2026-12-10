"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useActiveIndustry } from "@/hooks/use-session";
import { apiClient } from "@/lib/api-client";

export type ExecutionMode = "SCHEMA" | "LLM" | "HYBRID" | "CACHE";
export const EXECUTION_MODES: ExecutionMode[] = ["SCHEMA", "LLM", "HYBRID", "CACHE"];

export interface LlmConfig {
  provider: string;
  providerLabel: string;
  model: string;
  temperature: number;
  maxTokens: number;
  updatedAt: string | null;
  updatedBy: string | null;
}

export interface CatalogModel {
  id: string;
  label: string;
  tier: string;
  /** Indicative USD per 1M tokens; null when the model is not priced in the catalog. */
  inputUsdPer1m: number | null;
  outputUsdPer1m: number | null;
}

export interface ProviderOption {
  id: string;
  label: string;
  configured: boolean;
  models: CatalogModel[];
}

export interface LlmPricingAssumptions {
  inputTokensPerQuestion: number;
  outputTokensPerQuestion: number;
  /** Monthly AI budget from the API settings (LLM_MONTHLY_BUDGET_USD). */
  monthlyBudgetUsd: number;
  source: string;
}

export interface LlmSettingsResponse {
  current: LlmConfig;
  providers: ProviderOption[];
  pricing: LlmPricingAssumptions;
}

type ModeCounts = Record<ExecutionMode, number>;

export interface GovernanceOverview {
  days: number;
  kpis: {
    totalQuestions: number;
    schemaQueries: number;
    llmQueries: number;
    hybridQueries: number;
    cachedQueries: number;
    avgResponseMs: number | null;
  };
  distribution: Array<{ mode: ExecutionMode; count: number }>;
  dailyTrend: Array<{ date: string } & ModeCounts>;
  byUser: Array<{ user: string; total: number } & ModeCounts>;
  recent: Array<{
    id: string;
    user: string;
    question: string | null;
    mode: ExecutionMode;
    responseMs: number | null;
    createdAt: string;
  }>;
  llm: LlmConfig;
}

export interface UsageRow {
  userId: string;
  user: string;
  role: "admin" | "user";
  calls: number;
  llmCalls: number;
  tokens: number;
  avgResponseMs: number | null;
  weekTokens: number;
  weekCalls: number;
  tokenLimit: number | null;
  callLimit: number | null;
}

export interface UsageOverview {
  days: number;
  kpis: {
    totalLlmCalls: number;
    totalTokens: number;
    mostUsedModel: string | null;
    activeUsers: number;
  };
  topUsers: UsageRow[];
  users: UsageRow[];
  models: Array<{ model: string; calls: number }>;
}

export interface AuditItem {
  id: string;
  user: string | null;
  action: string;
  details: string | null;
  createdAt: string;
}

export interface AuditResponse {
  items: AuditItem[];
  counts: Record<string, number>;
  categories: string[];
}

export interface DqRule {
  id: string;
  name: string;
  dimension: string;
  dataset: string;
  severity: string;
  enabled: boolean;
  custom: boolean;
}

export interface AdminActionResult {
  ok: boolean;
  action: string;
  message: string;
}

export type ResetUsageKind = "tokens" | "calls" | "both";

export interface ResetUsageResult extends AdminActionResult {
  reset: ResetUsageKind;
  deletedRows: number;
  updatedRows: number;
  allUsers: boolean;
  userId: string | null;
}

const ADMIN = ["admin"] as const;

const DEFAULT_PRICING: LlmPricingAssumptions = {
  inputTokensPerQuestion: 2000,
  outputTokensPerQuestion: 500,
  monthlyBudgetUsd: 50,
  source: "app/config/llm_catalog.py",
};

type RawProvider = Omit<ProviderOption, "models"> & { models?: Array<CatalogModel | string> };
type RawLlmSettings = Omit<LlmSettingsResponse, "providers" | "pricing"> & {
  providers?: RawProvider[];
  pricing?: Partial<LlmPricingAssumptions>;
};

/** Fills gaps so the page renders even against an API that predates the catalog payload. */
export function normalizeLlmSettings(raw: RawLlmSettings): LlmSettingsResponse {
  return {
    current: raw.current,
    providers: (raw.providers ?? []).map((provider) => ({
      ...provider,
      models: (provider.models ?? []).map((model) =>
        typeof model === "string"
          ? { id: model, label: model, tier: "", inputUsdPer1m: null, outputUsdPer1m: null }
          : model,
      ),
    })),
    pricing: { ...DEFAULT_PRICING, ...raw.pricing },
  };
}

export function useLlmSettings() {
  return useQuery({
    queryKey: [...ADMIN, "llm"],
    queryFn: async () =>
      normalizeLlmSettings(await apiClient.get<RawLlmSettings>("/api/v1/admin/llm")),
  });
}

export function useUpdateLlmSettings() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: Pick<LlmConfig, "provider" | "model" | "temperature" | "maxTokens">) =>
      normalizeLlmSettings(await apiClient.put<RawLlmSettings>("/api/v1/admin/llm", body)),
    onSuccess: (data) => {
      queryClient.setQueryData([...ADMIN, "llm"], data);
      void queryClient.invalidateQueries({ queryKey: [...ADMIN, "audit"] });
      void queryClient.invalidateQueries({ queryKey: [...ADMIN, "governance"] });
    },
  });
}

export function useGovernance(days: number) {
  return useQuery({
    queryKey: [...ADMIN, "governance", days],
    queryFn: () =>
      apiClient.get<GovernanceOverview>(`/api/v1/admin/governance?days=${days}`),
    refetchInterval: 30_000,
  });
}

export function useUsageOverview(days: number) {
  return useQuery({
    queryKey: [...ADMIN, "usage", days],
    queryFn: () => apiClient.get<UsageOverview>(`/api/v1/admin/usage?days=${days}`),
    refetchInterval: 30_000,
  });
}

export interface ChatQualityItem {
  responseId: string;
  askedAt: string | null;
  question: string;
  readAs: string | null;
  reason: string | null;
  note: string | null;
  outcome: string;
  engine: string | null;
  plan: Record<string, unknown> | null;
  sql: string | null;
  verifiedEntry: string;
}

export interface ChatQuality {
  days: number;
  questions: number;
  outcomes: Record<string, number>;
  rates: Record<"answeredPct" | "governedPct" | "aiSqlPct" | "clarifiedPct" | "failedPct" | "approvalPct", number | null>;
  engines: Record<string, number>;
  verifiedUsed: number;
  ratings: { up: number; down: number; downReasons: Record<string, number> };
  latencyMs: { p50: number | null; p95: number | null };
  review: ChatQualityItem[];
  repeatedClarifications: Array<{ question: string; times: number; verifiedEntry: string }>;
  /** Thumbs-up answers whose plan can be locked (paste lockedEntry into verified_questions.yaml). */
  lockCandidates?: Array<{
    responseId: string;
    question: string;
    readAs: string | null;
    aiPlanned: boolean;
    plan: Record<string, unknown>;
    lockedEntry: string;
  }>;
  truncated: boolean;
}

/** Learning loop: how real chat questions were handled and rated (active industry). */
export function useChatQuality(days: number) {
  const industry = useActiveIndustry();
  return useQuery({
    queryKey: [...ADMIN, "chat-quality", industry, days],
    queryFn: () => apiClient.get<ChatQuality>(`/api/v1/chat/quality?days=${days}`, { industry }),
  });
}

export function useResetLlmUsage() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: { userId: string | null; allUsers: boolean; reset: ResetUsageKind }) =>
      apiClient.post<ResetUsageResult>("/api/v1/admin/usage/reset", {
        user_id: body.userId,
        all_users: body.allUsers,
        reset: body.reset,
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: [...ADMIN, "usage"] });
      void queryClient.invalidateQueries({ queryKey: [...ADMIN, "governance"] });
      void queryClient.invalidateQueries({ queryKey: [...ADMIN, "audit"] });
      void queryClient.invalidateQueries({ queryKey: ["auth", "me", "usage"] });
    },
  });
}

export function useAudit(category: string | null) {
  return useQuery({
    queryKey: [...ADMIN, "audit", category],
    queryFn: () =>
      apiClient.get<AuditResponse>(
        `/api/v1/admin/audit${category ? `?category=${encodeURIComponent(category)}` : ""}`,
      ),
  });
}

export function useDqRules() {
  const industry = useActiveIndustry();
  return useQuery({
    queryKey: [...ADMIN, "dq-rules", industry],
    queryFn: () => apiClient.get<DqRule[]>("/api/v1/admin/dq/rules", { industry }),
  });
}

/** Runs one admin action (refresh / toggle) and refreshes the views it affects. */
export function useAdminAction() {
  const industry = useActiveIndustry();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ path, body }: { key: string; path: string; body?: unknown }) =>
      apiClient.post<AdminActionResult>(`/api/v1/admin/${path}`, body ?? {}, { industry }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: [...ADMIN, "audit"] });
      void queryClient.invalidateQueries({ queryKey: [...ADMIN, "dq-rules", industry] });
      void queryClient.invalidateQueries({ queryKey: ["data-reliability", industry] });
      void queryClient.invalidateQueries({ queryKey: ["trust-snapshot", industry] });
    },
  });
}
