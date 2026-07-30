import {
  FIXED_TURN_COST_COMPARISON_TURNS,
  type ChatMessage,
  type PreviousDecision,
  type RoutingDecision,
  type RoutingStrategy,
} from "@dari/router-core";

export type RoutingLeaseDecision = {
  decision: RoutingDecision;
  completedTurns: number;
  turnInLease: number;
};

export function leasedRoutingDecision(args: {
  strategy: RoutingStrategy;
  messages: ChatMessage[];
  previousDecision?: PreviousDecision;
}): RoutingLeaseDecision | null {
  if (args.strategy !== "slm" || !args.previousDecision) {
    return null;
  }
  const completedTurns = args.messages.filter(
    (message) => message.role === "assistant",
  ).length;
  const completedInLease = completedTurns % FIXED_TURN_COST_COMPARISON_TURNS;
  if (completedInLease === 0) return null;

  return {
    decision: {
      selectedModel: args.previousDecision.model,
      reasoningEffort: args.previousDecision.reasoningEffort,
      reason:
        args.previousDecision.reason ||
        `Continuing the current ${FIXED_TURN_COST_COMPARISON_TURNS}-turn routing lease.`,
    },
    completedTurns,
    turnInLease: completedInLease + 1,
  };
}
