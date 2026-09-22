import { RouterFrameworkError } from "@mupt-ai/dari-router";
import {
  assignStableAnonymousActions,
  compactRoutingHistory,
  JEV_SELECTOR_CONTEXT_WINDOW_CHARS,
  JevSelectorOutputError,
  resolveJevSelectorConfig,
  RouterCoreError,
  selectWithJev,
  sessionRng,
  type JevSelection,
  type JevSelectorConfig,
} from "@mupt-ai/dari-router/policy-engine";

import { HttpError, httpErrorFrom } from "../http/errors";
import {
  SelectorOutputError,
  type SelectorAdapterArgs,
  type SelectorBackend,
  type SelectorRun,
} from "./routing";

const ROUTER_HISTORY_CHAR_BUDGET = 16_000;

// TypeSafe Jev as the dari-strategy selector: the same anonymized selector
// input the GRPO policy consumes, rendered by the package into typed Choice
// questions. Everything that reads Jev's answers lives in
// @mupt-ai/dari-router; this adapter only carries the selection through the
// backend's trace and error contract.
export function createJevPolicySelectorBackend(input: JevSelectorConfig): SelectorBackend {
  let config: ReturnType<typeof resolveJevSelectorConfig>;
  try {
    config = resolveJevSelectorConfig(input);
  } catch (error) {
    throw error instanceof RouterCoreError ? httpErrorFrom(error) : error;
  }
  const selectorModel = `typesafe/${config.model}`;
  return {
    selectorModel,
    // Jev always speaks the lease protocol: the menu comes from the selector
    // config, not something discovered from an endpoint.
    negotiatedLeaseTurns: async () => config.leaseTurns,
    contextWindowChars: async () => JEV_SELECTOR_CONTEXT_WINDOW_CHARS,
    prepareMessages: (messages) => compactRoutingHistory(messages, ROUTER_HISTORY_CHAR_BUDGET),
    select: async (args) => {
      if (args.leaseContextEnabled === false) {
        throw new HttpError(
          500,
          "The Jev selector requires lease context. " +
            "Enable lease_context_enabled on this router or use a different selector.",
          "configuration_error",
        );
      }
      if (args.candidates.length === 1) {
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
      // Conversation-stable letters over the full roster, exactly like the
      // GRPO policy, so lease-history actions keep their meaning turn over
      // turn.
      const slots = assignStableAnonymousActions(
        args.allCandidates ?? args.candidates,
        args.candidates,
        args.sessionId === undefined ? Math.random : sessionRng(args.sessionId),
      );
      let selection: JevSelection;
      try {
        selection = await selectWithJev(args.selectorInput, slots, config);
      } catch (error) {
        throw jevSelectorError(error, args, selectorModel);
      }
      const { decision, request, response } = selection;
      return {
        decision,
        selectorModel: `typesafe/${response.model}`,
        candidates: args.candidates,
        selectorInput: args.selectorInput,
        // The trace carries the Jev request so decision details show the
        // exact state and questions that produced the answers.
        selectorRequest: {
          model: selectorModel,
          messages: [{ role: "user", content: JSON.stringify(request) }],
        },
        outputText: JSON.stringify(response.answers),
        usage: {
          input: response.usage.input_tokens,
          output: response.usage.output_tokens,
          totalTokens: response.usage.input_tokens + response.usage.output_tokens,
          jev_model: response.model,
          action_confidence: response.answers.action.confidence,
          ...(response.answers.lease === undefined
            ? {}
            : {
                selected_lease_turns: decision.leaseTurnsRemaining! + 1,
                lease_confidence: response.answers.lease.confidence,
              }),
        },
        latencyMs: Date.now() - args.startedAt,
      } satisfies SelectorRun;
    },
  };
}

function jevSelectorError(
  error: unknown,
  args: SelectorAdapterArgs,
  selectorModel: string,
): unknown {
  if (error instanceof RouterCoreError) {
    const mapped = httpErrorFrom(error);
    if (error.kind !== "selector_output") return mapped;
    return new SelectorOutputError(mapped, {
      selectorModel,
      candidates: args.candidates,
      selectorInput: args.selectorInput,
      selectorRequest: args.selectorRequest,
      outputText: error.message,
      usage: jevUsageFromError(error),
      latencyMs: Date.now() - args.startedAt,
    });
  }
  if (error instanceof RouterFrameworkError) {
    return new HttpError(502, error.message, "selector_execution_failed");
  }
  return error;
}

function jevUsageFromError(error: RouterCoreError): Record<string, unknown> | null {
  if (!(error instanceof JevSelectorOutputError) || error.usage === null) return null;
  return {
    input: error.usage.input_tokens,
    output: error.usage.output_tokens,
    totalTokens: error.usage.input_tokens + error.usage.output_tokens,
  };
}
