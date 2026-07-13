import { routeDecision } from "../strategies/route_decision";
import { isRecord, type RoutingDecision } from "../types";
import type { PreparedChatCompletion } from "./prepare_chat_completion";

export async function selectAndReportDecision(
  prepared: PreparedChatCompletion,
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
    // All paths attach their decision so provider failures and prefix
    // entries are attributed correctly; only selector-backed strategies
    // have selector telemetry.
    if (routed.run) {
      reporter.attachSelectorRun(routed.run);
    } else {
      reporter.attachDecision(routed.decision);
    }
    if (routed.details) reporter.attachDecisionDetails(routed.details);
    return routed.decision;
  } catch (error) {
    const decisionDetails =
      isRecord(error) && isRecord(error.decisionDetails)
        ? error.decisionDetails
        : null;
    if (decisionDetails) reporter.attachDecisionDetails(decisionDetails);
    reporter.reportSelectorFailure(error);
    throw error;
  }
}
