import type { RoutingConversationStep } from "../../lib/routingConversations";
import { formatShortDate } from "./activityMetrics";

export function conversationStepRouteMetadata(
  step: Pick<
    RoutingConversationStep,
    | "selected_model"
    | "selected_reasoning_effort"
    | "selected_provider"
    | "received_at"
  >,
): string {
  const model = step.selected_model ?? "Selector Unresolved";
  const route = step.selected_reasoning_effort
    ? `${model} ${step.selected_reasoning_effort}`
    : model;
  return [route, step.selected_provider, formatShortDate(step.received_at)]
    .filter((value): value is string => value !== null)
    .join(" · ");
}
