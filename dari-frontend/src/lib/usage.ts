import { apiFetch } from "@/lib/api";

export type CostLlmTotals = {
  event_count: number;
  total_cost_usd: string;
  input_tokens: number;
  cached_input_tokens: number;
  reasoning_tokens: number;
  output_tokens: number;
};

export type CostSandboxTotals = {
  event_count: number;
  total_cost_usd: string;
  duration_ms: number;
};

export type OrganizationUsage = {
  scope_kind: "organization";
  scope_id: string;
  event_count: number;
  total_cost_usd: string;
  llm: CostLlmTotals;
  sandbox: CostSandboxTotals;
  cost_by_provider: Record<string, string>;
  credit_granted_usd: string;
  credit_used_usd: string;
  credit_remaining_usd: string;
  credit_exhausted: boolean;
  next_credit_expiration_at: string | null;
  billing_plan: "free" | "pro" | null;
  billing_subscription_cancel_at_period_end: boolean | null;
  billing_subscription_current_period_end: string | null;
};

export async function getOrganizationUsage(
  organizationId: string
): Promise<OrganizationUsage> {
  return apiFetch<OrganizationUsage>(`/v1/organizations/${organizationId}/usage`);
}
