import { SELECTOR_LEASE_TURNS } from "@mupt-ai/dari-router/policy-engine";

import { HttpError } from "../http/errors";
import { scrubSecrets } from "../telemetry/scrub";
import {
  selectModel,
  type SelectorAdapterArgs,
  type SelectorBackend,
  type SelectorRun,
} from "./routing";

// Wraps the GRPO policy selector so an unreachable or wedged policy endpoint
// degrades to a real LLM selector decision instead of failing the request (or
// pinning the serving model on speculative turns). The fallback re-runs the
// full selection pipeline because the selector request must be rebuilt for the
// fallback backend's context window and message preparation.
export function withSelectorFallback(
  primary: SelectorBackend,
  fallback: SelectorBackend,
): SelectorBackend {
  const negotiatedLeaseTurns = primary.negotiatedLeaseTurns;
  const maxImages = primary.maxImages;
  return {
    selectorModel: primary.selectorModel,
    contextWindowChars: primary.contextWindowChars,
    ...(primary.prepareMessages ? { prepareMessages: primary.prepareMessages } : {}),
    ...(maxImages
      ? {
          // Discovery failure means the endpoint is unreachable; select will
          // fall back to the LLM selector, which routes on placeholders.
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
        const code = error instanceof HttpError ? error.code : "selector_execution_failed";
        console.error(
          "primary selector failed; falling back to LLM selector",
          JSON.stringify({
            code,
            fallback_selector_model: fallback.selectorModel,
            message: scrubSecrets(errorMessage(error)),
          }),
        );
        return selectWithFallback(args, fallback);
      }
    },
  };
}

// Re-runs selection with the fallback backend. The adapter extras are dropped
// because they were built for the primary; selectModel rebuilds them for the
// fallback's context window and message preparation.
async function selectWithFallback(
  args: SelectorAdapterArgs,
  fallback: SelectorBackend,
): Promise<SelectorRun> {
  const {
    selectorModel: _selectorModel,
    selectorInput: _selectorInput,
    selectorRequest: _selectorRequest,
    startedAt: _startedAt,
    ...selectArgs
  } = args;
  const run = await selectModel({ ...selectArgs, selectorBackend: fallback });
  return {
    ...run,
    decision: {
      ...run.decision,
      reason: `Policy unavailable; LLM fallback: ${run.decision.reason}`,
    },
  };
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}
