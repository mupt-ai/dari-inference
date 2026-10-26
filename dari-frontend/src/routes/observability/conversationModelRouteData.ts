import type {
  RoutingConversationStep,
  RoutingRouteStep,
} from "@/lib/routingConversations";
import type { ReasoningEffort } from "@/lib/reasoning";

export type ModelRouteTotal = {
  model: string;
  thinkingLevel: ReasoningEffort | null;
  provider: string | null;
  messages: number;
  modelSteps: number;
  tokens: number;
  spend: number;
};

export function modelRouteDescription(
  routePath: readonly RoutingRouteStep[],
  totalModelSteps: number,
): string {
  if (routePath.length === 0) return "No downstream model was selected.";

  const modelCount = new Set(routePath.map((route) => route.model)).size;
  return `${modelCount} ${modelCount === 1 ? "Model" : "Models"} Used · ${routePath.length} ${routePath.length === 1 ? "Route Segment" : "Route Segments"} · ${totalModelSteps} ${totalModelSteps === 1 ? "Model Step" : "Model Steps"}`;
}

export function modelRouteTotals(
  steps: RoutingConversationStep[],
): ModelRouteTotal[] {
  const totals = new Map<string, ModelRouteTotal>();
  for (const step of steps) {
    const model = step.selected_model ?? "Selector Unresolved";
    const thinkingLevel = step.selected_reasoning_effort;
    const provider = step.selected_provider;
    const key = JSON.stringify([provider, model, thinkingLevel]);
    const total = totals.get(key) ?? {
      model,
      thinkingLevel,
      provider,
      messages: 0,
      modelSteps: 0,
      tokens: 0,
      spend: 0,
    };
    total.messages += step.request_kind === "user_message" ? 1 : 0;
    total.modelSteps += 1;
    total.tokens += step.provider_total_tokens ?? 0;
    total.spend += Number(step.provider_spend_usd ?? 0);
    totals.set(key, total);
  }
  return [...totals.values()];
}
