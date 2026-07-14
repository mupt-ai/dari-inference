import {
  executeNonStreaming,
  executeStreaming,
  prepareProviderExecution,
  type SpeculativeProvider,
} from "../providers/execution";
import { startSpeculativeRoutingProvider } from "../providers/speculative_completion";
import {
  candidatesForSpeculation,
  isSelectorStrategy,
} from "../strategies/route_decision";
import type { RoutingDecision } from "../types";
import type { PreparedRoutedCompletion } from "./prepare_routed_completion";

export function startSpeculativeCompletion(
  prepared: PreparedRoutedCompletion,
): SpeculativeProvider | null {
  const candidates = candidatesForSpeculation({
    strategy: prepared.routing.strategy,
    candidates: prepared.routing.candidates,
    credentials: prepared.credentials,
    previousDecision: prepared.routing.previousDecision,
    costEstimates: prepared.routing.costEstimates,
  });
  return startSpeculativeRoutingProvider({
    enabled:
      prepared.credentials.speculative_routing === true &&
      isSelectorStrategy(prepared.routing.strategy) &&
      !prepared.interaction.stream,
    previousDecision: prepared.routing.previousDecision,
    candidates,
    interaction: prepared.interaction,
    credentials: prepared.credentials,
    pricing: prepared.routing.pricing,
    conversationId: prepared.routing.conversationId,
    promptCacheKey: prepared.interaction.promptCacheKey,
  });
}

export async function executeRoutedCompletion(args: {
  prepared: PreparedRoutedCompletion;
  decision: RoutingDecision;
  speculativeProvider: SpeculativeProvider | null;
}): Promise<Response> {
  const { prepared, decision } = args;
  const execution = prepareProviderExecution({
    decision,
    credentials: prepared.credentials,
    billable: prepared.billable,
    routerId: prepared.routerId,
    pricing: prepared.routing.pricing,
    conversationId: prepared.routing.conversationId,
    promptCacheKey: prepared.interaction.promptCacheKey,
  });
  const common = {
    requestId: prepared.requestId,
    interaction: prepared.interaction,
    decision,
    execution,
    reporter: prepared.reporter,
    protocol: prepared.protocol,
  };
  return prepared.interaction.stream
    ? await executeStreaming(common)
    : await executeNonStreaming({ ...common, speculativeProvider: args.speculativeProvider });
}
