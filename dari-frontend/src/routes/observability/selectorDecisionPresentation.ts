import type { RoutingConversationStep } from "@/lib/routingConversations";

const DECISION_SOURCE_CHIPS: Record<string, { label: string; title: string }> = {
  selector: {
    label: "Decided",
    title: "The policy chose on this turn, on the critical path.",
  },
  speculative_selector: {
    label: "Decided",
    title:
      "The policy chose off the critical path while the predicted model already executed.",
  },
  lease_hold: {
    label: "Leased",
    title: "Served the committed lease pair; the policy was not consulted.",
  },
  session_pin: {
    label: "Pinned",
    title:
      "Served the session's pinned model and thinking level; the policy was not consulted.",
  },
  role_model: {
    label: "Role Rule",
    title:
      "Served the router's fixed model for this role; the policy was not consulted.",
  },
  prefetched_lease: {
    label: "Decided",
    title:
      "The policy chose two turns earlier, off the critical path; the stored decision applied here.",
  },
};

export function decisionSourceChipDetails(
  step: Pick<RoutingConversationStep, "decision_source" | "selector_policy_bypassed">,
): { label: string; title: string } | null {
  if (step.selector_policy_bypassed) {
    return {
      label: "Auto-Selected",
      title:
        "Only one compatible model and thinking level was available; the policy was not run.",
    };
  }
  return step.decision_source === null
    ? null
    : DECISION_SOURCE_CHIPS[step.decision_source] ?? null;
}

export function selectorThinkingAvailable(
  step: Pick<RoutingConversationStep, "selector_output_url" | "selector_policy_bypassed">,
): boolean {
  return !step.selector_policy_bypassed && step.selector_output_url !== null;
}
