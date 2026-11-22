import { HttpError } from "@mupt-ai/dari-gateway/http/errors";
import type { SelectorAdapterArgs, SelectorRun } from "@mupt-ai/dari-gateway/strategies/routing";

/**
 * Shared opening of the lease-protocol policy selectors (GRPO, Jev). Refuses
 * a router without lease context, since these policies are built around
 * lease-history context and would silently degrade without it, and skips the
 * policy when only one candidate remains.
 */
export function leasePolicyPreflight(
  args: SelectorAdapterArgs,
  selectorName: string,
  selectorModel: string,
): SelectorRun | null {
  if (args.leaseContextEnabled === false) {
    throw new HttpError(
      500,
      `The ${selectorName} requires lease context. ` +
        "Enable lease_context_enabled on this router or use a different selector.",
      "configuration_error",
    );
  }
  if (args.candidates.length !== 1) return null;
  const only = args.candidates[0]!;
  return {
    decision: {
      selectedModel: only.model,
      reasoningEffort: only.reasoningEffort,
      reason: "The router has only one compatible model/thinking-level pair.",
    },
    selectorModel,
    candidates: args.candidates,
    selectorInput: args.selectorInput,
    selectorRequest: args.selectorRequest,
    outputText: "",
    usage: { policy_bypassed: "single_candidate" },
    latencyMs: Date.now() - args.startedAt,
  };
}
