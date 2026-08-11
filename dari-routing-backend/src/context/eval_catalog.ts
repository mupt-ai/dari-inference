import type { PublicEvalCatalogCard } from "../types";
import type { RouterEval } from "@mupt-ai/dari-router/policy-engine";

// The SLM policy is trained with public benchmark scorecards in every selector
// prompt. Serving must present the same evidence: convert the resolve's public
// catalog into selector-visible evals. Cards without a sync timestamp or
// scores carry no signal and are dropped; order is preserved from the resolve
// so identical resolves produce identical prompts.
export function publicCatalogSelectorEvals(
  catalog: PublicEvalCatalogCard[] | null | undefined,
): RouterEval[] {
  if (!catalog) return [];
  return catalog.filter((card) => card.updated_at !== null && card.scores.length > 0);
}
