import { SELECTOR_LEASE_TURNS } from "@mupt-ai/dari-router/policy-engine";

import { HttpError } from "@mupt-ai/dari-gateway/http/errors";
import { scrubSecrets } from "@mupt-ai/dari-gateway/telemetry/scrub";
import {
  selectModel,
  type SelectorAdapterArgs,
  type SelectorBackend,
  type SelectorRun,
} from "@mupt-ai/dari-gateway/strategies/routing";

// Wraps the GRPO policy selector so an unreachable or wedged policy endpoint
// degrades to the next selector in line instead of failing the request (or
// pinning the serving model on speculative turns). Fallbacks are tried in
// order and each re-runs the full selection pipeline, because the selector
// request must be rebuilt for that backend's context window and message
// preparation.
export function withSelectorFallback(
  primary: SelectorBackend,
  ...fallbacks: [SelectorBackend, ...SelectorBackend[]]
): SelectorBackend {
  const negotiatedLeaseTurns = primary.negotiatedLeaseTurns;
  const maxImages = primary.maxImages;
  return {
    selectorModel: primary.selectorModel,
    contextWindowChars: primary.contextWindowChars,
    ...(primary.prepareMessages ? { prepareMessages: primary.prepareMessages } : {}),
    ...(primary.evalRelevance ? { evalRelevance: primary.evalRelevance } : {}),
    ...(maxImages
      ? {
          // Discovery failure means the endpoint is unreachable; select will
          // fall back to selectors that route on placeholders.
          maxImages: async () => {
            try {
              return await maxImages();
            } catch {
              return 0;
            }
          },
        }
      : {}),
    ...(negotiatedLeaseTurns
      ? {
          // Discovery failure means the endpoint is unreachable, not that the
          // deployed policy stopped speaking the lease protocol. Keep reporting
          // the lease menu so the runtime stays on per-turn selection (where the
          // select fallback engages every turn) instead of flipping into the
          // stateless hold, which would pin the prior model without consulting
          // any selector for the rest of its window.
          negotiatedLeaseTurns: async () => {
            try {
              return await negotiatedLeaseTurns();
            } catch (error) {
              console.error(
                "selector lease discovery failed; assuming the lease protocol",
                scrubSecrets(errorMessage(error)),
              );
              return SELECTOR_LEASE_TURNS;
            }
          },
        }
      : {}),
    select: async (args) => {
      try {
        return await primary.select(args);
      } catch (error) {
        return selectWithFallbacks(args, primary, error, fallbacks);
      }
    },
  };
}

// Re-runs selection with each fallback in turn until one decides; the last
// failure propagates. The adapter extras are dropped because they were built
// for the primary; selectModel rebuilds them for each fallback's context
// window and message preparation.
async function selectWithFallbacks(
  args: SelectorAdapterArgs,
  primary: SelectorBackend,
  primaryError: unknown,
  fallbacks: readonly SelectorBackend[],
): Promise<SelectorRun> {
  const {
    selectorModel: _selectorModel,
    selectorInput: _selectorInput,
    selectorRequest: _selectorRequest,
    startedAt: _startedAt,
    ...selectArgs
  } = args;
  let failed = primary;
  let error = primaryError;
  for (const fallback of fallbacks) {
    logFallback(failed, fallback, error);
    try {
      const run = await selectModel({ ...selectArgs, selectorBackend: fallback });
      return {
        ...run,
        decision: {
          ...run.decision,
          reason: `Policy unavailable; ${fallback.selectorModel} fallback: ${run.decision.reason}`,
        },
      };
    } catch (fallbackError) {
      failed = fallback;
      error = fallbackError;
    }
  }
  throw error;
}

function logFallback(failed: SelectorBackend, fallback: SelectorBackend, error: unknown): void {
  console.error(
    "selector failed; falling back to the next selector",
    JSON.stringify({
      code: error instanceof HttpError ? error.code : "selector_execution_failed",
      failed_selector_model: failed.selectorModel,
      fallback_selector_model: fallback.selectorModel,
      message: scrubSecrets(errorMessage(error)),
    }),
  );
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}
