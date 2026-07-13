import {
  executeNonStreaming,
  executeStreaming,
  prepareProviderExecution,
  type SpeculativeProvider,
} from "../providers/execution";
import { startSpeculativeRoutingProvider } from "../providers/speculative_completion";
import {
  candidateModelsForSpeculation,
  isSelectorStrategy,
} from "../strategies/route_decision";
import type { RoutingDecision } from "../types";
import type { PreparedChatCompletion } from "./prepare_chat_completion";

export function startSpeculativeCompletion(
  prepared: PreparedChatCompletion,
): SpeculativeProvider | null {
  const candidateModels = candidateModelsForSpeculation({
    strategy: prepared.routing.strategy,
    candidateModels: prepared.routing.candidateModels,
    credentials: prepared.credentials,
    previousDecision: prepared.routing.previousDecision,
    costEstimates: prepared.routing.costEstimates,
  });
  return startSpeculativeRoutingProvider({
    enabled:
      prepared.credentials.speculative_routing === true &&
      isSelectorStrategy(prepared.routing.strategy) &&
      prepared.payload.stream !== true,
    previousDecision: prepared.routing.previousDecision,
    candidateModels,
    payload: prepared.payload,
    credentials: prepared.credentials,
    pricing: prepared.routing.pricing,
    conversationId: prepared.routing.conversationId,
  });
}

export async function executeChatCompletion(args: {
  prepared: PreparedChatCompletion;
  decision: RoutingDecision;
  speculativeProvider: SpeculativeProvider | null;
}): Promise<Response> {
  const { prepared, decision, speculativeProvider } = args;
  const execution = prepareProviderExecution({
    decision,
    credentials: prepared.credentials,
    billable: prepared.billable,
    routerId: prepared.routerId,
    pricing: prepared.routing.pricing,
    conversationId: prepared.routing.conversationId,
    defaultReasoningEffort: prepared.credentials.default_reasoning_effort,
  });
  const responseArgs = {
    requestId: prepared.requestId,
    payload: prepared.payload,
    decision,
    execution,
    reporter: prepared.reporter,
  };
  return prepared.payload.stream
    ? await executeStreaming(responseArgs)
    : await executeNonStreaming({ ...responseArgs, speculativeProvider });
}
