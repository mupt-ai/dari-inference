import type { ResolvedProviderKeySource } from "@/lib/auth";

// How the request was paid for. Subscription steps run on a personal
// Codex/Claude Code plan, so their cost is what the same traffic would have
// cost on the provider API rather than an amount anyone was charged.
export function resolvedKeySourceLabel(
  source: ResolvedProviderKeySource | null
): string {
  if (source === "managed") return "Dari Managed";
  if (source === "subscription") return "Subscription";
  if (source === "user") return "Your Key";
  return "Unknown";
}

export function resolvedKeySourceDetail(
  source: ResolvedProviderKeySource | null
): string {
  if (source === "managed") return "Billed to organization credits";
  if (source === "subscription") return "Personal plan · imputed API cost";
  if (source === "user") return "Billed to your provider account";
  return "No provider was selected";
}
