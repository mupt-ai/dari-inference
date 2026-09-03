import type { RoutingConversationStep } from "../../lib/routingConversations";

export type IndexedConversationStep = {
  step: RoutingConversationStep;
  index: number;
  previous?: RoutingConversationStep;
};

export type ConversationTimelineEntry =
  | { kind: "step"; item: IndexedConversationStep }
  | {
      kind: "continuations";
      items: IndexedConversationStep[];
    };

export function groupConversationTimelineSteps(
  steps: RoutingConversationStep[],
  totalSteps: number,
): ConversationTimelineEntry[] {
  const indexOffset = Math.max(totalSteps - steps.length, 0);
  const indexed = steps.map((step, position) => ({
    step,
    index: indexOffset + position,
    previous: steps[position - 1],
  }));
  const entries: ConversationTimelineEntry[] = [];
  let pending: IndexedConversationStep[] = [];

  const flushContinuations = () => {
    if (pending.length === 0) return;
    if (pending.length < 3) {
      entries.push(
        ...pending.map((item) => ({ kind: "step" as const, item })),
      );
    } else {
      entries.push({
        kind: "continuations",
        items: pending,
      });
    }
    pending = [];
  };

  for (const item of indexed) {
    if (item.step.request_kind === "tool_continuation") {
      pending.push(item);
      continue;
    }
    flushContinuations();
    entries.push({ kind: "step", item });
  }
  flushContinuations();

  return entries;
}
