import { routeLabel } from "../../lib/reasoning";
import type { RoutingConversationStep } from "../../lib/routingConversations";
import { formatShortDate } from "./activityMetrics";

type StepRoute = Pick<
  RoutingConversationStep,
  "selected_model" | "selected_reasoning_effort" | "selected_provider"
>;

export function conversationStepRouteMetadata(
  step: StepRoute &
    Pick<RoutingConversationStep, "received_at"> &
    Partial<Pick<RoutingConversationStep, "error_message">>,
): string {
  const route = routeLabel(
    step.selected_model ?? step.error_message ?? "No Model Selected",
    step.selected_reasoning_effort,
  );
  return [route, step.selected_provider, formatShortDate(step.received_at)]
    .filter((value): value is string => value !== null)
    .join(" · ");
}

export function routeChangeLabel(
  previous: StepRoute | undefined,
  step: StepRoute,
): "Model Switched" | "Thinking Level Changed" | null {
  if (!previous?.selected_model || !step.selected_model) return null;
  if (previous.selected_model !== step.selected_model) return "Model Switched";
  if (
    previous.selected_reasoning_effort !== null &&
    step.selected_reasoning_effort !== null &&
    previous.selected_reasoning_effort !== step.selected_reasoning_effort
  ) {
    return "Thinking Level Changed";
  }
  return null;
}
