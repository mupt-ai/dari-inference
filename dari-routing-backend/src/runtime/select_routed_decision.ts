import { routeDecision } from "../strategies/route_decision";
import { isRecord, type RoutingDecision } from "../types";
import type { PreparedRoutedCompletion } from "./prepare_routed_completion";

export async function selectAndReportDecision(
  prepared: PreparedRoutedCompletion,
): Promise<RoutingDecision> {
  const { credentials, payload, reporter, routing } = prepared;
  try {
    const routed = await routeDecision({
      strategy: routing.strategy,
      payload,
      candidateModels: routing.candidateModels,
      credentials,
      previousDecision: routing.previousDecision,
      costEstimates: routing.costEstimates,
      conversationId: routing.conversationId,
      reasoningEffortByModel: routing.reasoningEffortByModel,
    });
    if (routed.run) reporter.attachSelectorRun(routed.run);
    else reporter.attachDecision(routed.decision);
    if (routed.details) reporter.attachDecisionDetails(routed.details);
    return routed.decision;
  } catch (error) {
    const details = isRecord(error) && isRecord(error.decisionDetails)
      ? error.decisionDetails
      : null;
    if (details) reporter.attachDecisionDetails(details);
    reporter.reportSelectorFailure(error);
    throw error;
  }
}
