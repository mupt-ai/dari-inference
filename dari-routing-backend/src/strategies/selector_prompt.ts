// The selector prompts are standalone so prompt review never requires reading
// request-assembly code. Per-request candidate pair data rides in the user
// message, keeping the system prompt byte-stable for provider prompt caching.

import {
  isRecord,
  routingCandidateKey,
  type CandidateCostEstimate,
  type ChatMessage,
  type CustomRouterRule,
  type PreviousDecision,
  type ReasoningEffort,
  type RouterEval,
  type RouterEvalScore,
  type RoutingCandidate,
} from "../types";

const IMAGE_OMITTED_PLACEHOLDER = "<image omitted>";

export const SELECTOR_SYSTEM_PROMPT = `You are Dari's model router. Pick the best candidate model/thinking-level pair for the user's request and, when requested, a second-best fallback on a distinct model.

# Selection procedure

1. Capability first: make sure the selected pair can reasonably handle the task. Consider both model capability and how much thinking the task needs; capability is never traded away for cost.
2. Use imported eval scorecards as benchmark evidence when relevant.
3. When several pairs are viable on capability, use cost_estimates as the deciding factor between them.
4. Prefer the previous_decision pair when the task hasn't changed.

# Cost comparison rules

- fixed_turn_cost_estimate.total_cost_usd is the primary cost metric whenever it is present. It estimates a fixed request-count agent loop from this decision point using current cache warmth, provider cache rules, cache hit probabilities, and output tokens folded into later requests.
- Candidates with fixed_turn_cost_estimate are the preferred cost-comparison pool when capability is otherwise comparable.
- Do not rank candidates by output_cost_per_mtok or est_input_cost_usd ahead of fixed_turn_cost_estimate.total_cost_usd. Do not discard those estimates just because some candidates lack them.
- For candidates without fixed_turn_cost_estimate, use est_input_cost_usd and output_cost_per_mtok as fallback cost evidence, and select such a candidate only when its capability and fallback pricing make it a better fit than candidates with fixed-turn estimates.

# Output

Return JSON matching the provided schema. selected_model and reasoning_effort must exactly match one candidate pair.
When fallback_config.enabled is true, choose the next-best candidate on a distinct model. When fallback_config.requires_different_provider is true, its provider prefix must also differ from selected_model. Return null fallback fields only when no eligible fallback exists. When fallback is disabled, return null fallback fields.`;

export const CUSTOM_SELECTOR_SYSTEM_PROMPT = `You are Dari's model router. Pick the best candidate model/thinking-level pair for the user's request and, when requested, a second-best fallback on a distinct model.
This router is configured with user-authored rules. Each custom_rules entry pairs a natural-language when condition with a model and an optional thinking_level. A null thinking_level means Auto: choose the most appropriate candidate thinking level for that rule's model. A non-null thinking_level pins the exact pair.
Decide which rule's when condition best describes the current request — judge the latest phase or intent of the conversation (for example planning versus implementation), not just the first message — and select that rule's model and either its pinned thinking_level or an appropriate enabled level when it is Auto.
custom_rules is ordered by model price, most expensive first; the order is presentation, not priority.
When several rules match, pick the one whose when condition is most specific to the current request.
When no rule matches, select default_target if it is set; its null thinking_level also means Auto. Otherwise prefer previous_decision when it is a candidate; otherwise pick the most capable candidate pair.
Prefer previous_decision while the matched rule (or task phase) hasn't changed.
Use cost_estimates only to break ties between rule-matched candidates or to choose among an Auto target's viable thinking levels; a rule match is never traded away for cost.
When using cost_estimates, fixed_turn_cost_estimate.total_cost_usd is the primary cost metric whenever present because it includes current cache warmth and projected loop cost. For candidates without fixed_turn_cost_estimate, use est_input_cost_usd and output_cost_per_mtok as fallback cost evidence. Do not rank by output_cost_per_mtok ahead of fixed_turn_cost_estimate.total_cost_usd.
Return JSON matching the provided schema.
selected_model and reasoning_effort must exactly match one candidate pair.
When fallback_config.enabled is true, choose the next-best candidate from the rule-resolved candidates on a distinct model. When fallback_config.requires_different_provider is true, its provider prefix must also differ from selected_model. Return null fallback fields only when no eligible fallback exists. When fallback is disabled, return null fallback fields.`;

type SelectorCandidate = {
  model: string;
  thinking_level: RoutingCandidate["reasoningEffort"];
};

type SelectorPreviousDecision = SelectorCandidate & { reason: string };

export type SelectorInput = {
  candidate_pairs: SelectorCandidate[];
  imported_evals: Array<Record<string, unknown>>;
  previous_decision: SelectorPreviousDecision | null;
  cost_estimates: CandidateCostEstimate[] | null;
  fallback_config: {
    enabled: boolean;
    requires_different_provider: boolean;
  };
  messages: ChatMessage[];
};

type SelectorCustomRule = Omit<CustomRouterRule, "thinking_level"> & {
  thinking_level: ReasoningEffort | null;
};

export type CustomSelectorInput = SelectorInput & {
  custom_rules: SelectorCustomRule[];
  default_target: {
    model: string;
    thinking_level: ReasoningEffort | null;
  } | null;
};

// Selector serialization must not include image bytes. The provider-facing
// request and prefix fingerprint still use the original content, while this
// stable placeholder preserves the selector's own prompt cache behavior.
export function selectorSafeMessages(messages: ChatMessage[]): ChatMessage[] {
  return messages.map((message) => {
    if (!Array.isArray(message.content)) return message;
    return {
      ...message,
      content: message.content.map((part) =>
        isRecord(part) && part.type === "image_url"
          ? { type: "image_url", image_url: { url: IMAGE_OMITTED_PLACEHOLDER } }
          : part
      ),
    };
  });
}

export function buildSelectorInput(args: {
  candidates: RoutingCandidate[];
  evals: RouterEval[];
  previousDecision: PreviousDecision | null;
  costEstimates: CandidateCostEstimate[] | null;
  messages: ChatMessage[];
  customRules?: CustomRouterRule[];
  defaultTarget?: {
    model: string;
    thinkingLevel: ReasoningEffort | null;
  } | null;
  modelFallbackEnabled?: boolean;
  fallbackRequiresDifferentProvider?: boolean;
}): SelectorInput | CustomSelectorInput {
  const input: SelectorInput = {
    candidate_pairs: args.candidates.map(({ model, reasoningEffort }) => ({
      model,
      thinking_level: reasoningEffort,
    })),
    imported_evals: formatImportedEvals(args.evals, args.candidates),
    previous_decision: args.previousDecision
      ? {
          model: args.previousDecision.model,
          thinking_level: args.previousDecision.reasoningEffort,
          reason: args.previousDecision.reason,
        }
      : null,
    cost_estimates: args.costEstimates,
    fallback_config: {
      enabled: args.modelFallbackEnabled === true,
      requires_different_provider:
        args.fallbackRequiresDifferentProvider !== false,
    },
    messages: args.messages,
  };
  if (args.customRules !== undefined) {
    (input as CustomSelectorInput).custom_rules = args.customRules.map(
      (rule) => ({
        ...rule,
        thinking_level: rule.thinking_level ?? null,
      }),
    );
    (input as CustomSelectorInput).default_target = args.defaultTarget
      ? {
          model: args.defaultTarget.model,
          thinking_level: args.defaultTarget.thinkingLevel,
        }
      : null;
  }
  return input;
}

function formatImportedEvals(
  evals: RouterEval[],
  candidates: RoutingCandidate[],
): Array<Record<string, unknown>> {
  return evals.flatMap((evalCard) => {
    const scores = matchingEvalScores(evalCard.scores, candidates);
    if (scores.length === 0) return [];
    return [
      {
        id: evalCard.id,
        name: evalCard.name,
        description: evalCard.description ?? null,
        min_score: evalCard.min_score,
        max_score: evalCard.max_score,
        scores,
      },
    ];
  });
}

function matchingEvalScores(
  scores: RouterEvalScore[],
  candidates: RoutingCandidate[],
): Array<Record<string, unknown>> {
  const uniqueCandidates = new Map(
    candidates.map((candidate) => [routingCandidateKey(candidate), candidate]),
  );
  return [...uniqueCandidates.values()].flatMap((candidate) => {
    const modelScores = scores.filter(
      (score) => score.model_id === candidate.model,
    );
    const exact = modelScores.find(
      (score) => score.thinking_level === candidate.reasoningEffort,
    );
    const generic = modelScores.find((score) => score.thinking_level == null);
    const match = exact ?? generic;
    if (!match) return [];
    return [
      {
        model_id: candidate.model,
        thinking_level: candidate.reasoningEffort,
        score: match.score,
        notes: match.notes ?? null,
      },
    ];
  });
}
