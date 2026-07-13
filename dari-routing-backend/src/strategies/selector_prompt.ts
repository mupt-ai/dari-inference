// The SLM selector's prompt, standalone so prompt review never requires
// reading request-assembly code. The system prompt is byte-stable across
// requests (it participates in the selector's own provider prompt cache);
// per-request data rides in the user message as JSON built by
// buildSelectorInput.

import type {
  CandidateCostEstimate,
  ChatMessage,
  CustomRouterRule,
  PreviousDecision,
  ReasoningEffort,
  RouterEval,
  RouterEvalScore,
} from "../types";

export const SELECTOR_SYSTEM_PROMPT = `You are Dari's model router. Pick exactly one candidate model for the user's request.

# Selection procedure

1. Capability first: make sure the selected model can reasonably handle the task — capability is never traded away for cost.
2. Use imported eval scorecards as benchmark evidence when relevant.
3. When several candidates are viable on capability, use cost_estimates as the deciding factor between them.
4. Prefer previous_decision.model when the task hasn't changed.

# Cost comparison rules

- fixed_turn_cost_estimate.total_cost_usd is the primary cost metric whenever it is present. It estimates a fixed request-count agent loop from this decision point using current cache warmth, provider cache rules, cache hit probabilities, and output tokens folded into later requests.
- Candidates with fixed_turn_cost_estimate are the preferred cost-comparison pool when capability is otherwise comparable.
- Do not rank candidates by output_cost_per_mtok or est_input_cost_usd ahead of fixed_turn_cost_estimate.total_cost_usd. Do not discard those estimates just because some candidates lack them.
- For candidates without fixed_turn_cost_estimate, use est_input_cost_usd and output_cost_per_mtok as fallback cost evidence, and select such a candidate only when its capability and fallback pricing make it a better fit than candidates with fixed-turn estimates.

# Output

Return JSON matching the provided schema. selected_model must exactly match one candidate.`;

export const CUSTOM_SELECTOR_SYSTEM_PROMPT = `You are Dari's model router. Pick exactly one candidate model for the user's request.
This router is configured with user-authored rules. Each custom_rules entry pairs a natural-language when condition with the candidate model to use for requests matching it.
Decide which rule's when condition best describes the current request — judge the latest phase or intent of the conversation (for example planning versus implementation), not just the first message — and select that rule's model.
custom_rules is ordered by model price, most expensive first; the order is presentation, not priority.
When several rules match, pick the one whose when condition is most specific to the current request.
When no rule matches, select default_model if it is set; otherwise prefer previous_decision.model when it is a candidate; otherwise pick the most capable candidate.
Prefer previous_decision.model while the matched rule (or task phase) hasn't changed.
Use cost_estimates only to break ties between rule-matched candidates; a rule match is never traded away for cost.
When using cost_estimates, fixed_turn_cost_estimate.total_cost_usd is the primary cost metric whenever present because it includes current cache warmth and projected loop cost. For candidates without fixed_turn_cost_estimate, use est_input_cost_usd and output_cost_per_mtok as fallback cost evidence. Do not rank by output_cost_per_mtok ahead of fixed_turn_cost_estimate.total_cost_usd.
Return JSON matching the provided schema.
selected_model must exactly match one candidate.`;

// Everything the selector is allowed to see about this request; serialized
// verbatim into the selector's user message. Field order is part of the
// logged prompt_json shape — keep it stable.
export type SelectorInput = {
  candidate_models: string[];
  imported_evals: Array<Record<string, unknown>>;
  previous_decision: PreviousDecision | null;
  cost_estimates: CandidateCostEstimate[] | null;
  messages: ChatMessage[];
};

export type CustomSelectorInput = SelectorInput & {
  custom_rules: CustomRouterRule[];
  default_model: string | null;
};

export function buildSelectorInput(args: {
  candidateModels: string[];
  evals: RouterEval[];
  previousDecision: PreviousDecision | null;
  costEstimates: CandidateCostEstimate[] | null;
  reasoningEffortByModel?: ReadonlyMap<string, ReasoningEffort | undefined>;
  messages: ChatMessage[];
  customRules?: CustomRouterRule[];
  defaultModel?: string | null;
}): SelectorInput | CustomSelectorInput {
  const input: SelectorInput = {
    candidate_models: args.candidateModels,
    imported_evals: formatImportedEvals(
      args.evals,
      new Set(args.candidateModels),
      args.reasoningEffortByModel,
    ),
    previous_decision: args.previousDecision,
    cost_estimates: args.costEstimates,
    messages: args.messages,
  };
  if (args.customRules !== undefined) {
    (input as CustomSelectorInput).custom_rules = args.customRules;
    (input as CustomSelectorInput).default_model = args.defaultModel ?? null;
  }
  return input;
}

function formatImportedEvals(
  evals: RouterEval[],
  candidateModels: ReadonlySet<string>,
  reasoningEffortByModel?: ReadonlyMap<string, ReasoningEffort | undefined>,
): Array<Record<string, unknown>> {
  return evals.flatMap((evalCard) => {
    // Scores for models outside the candidate set must not reach the
    // selector: a pruned (or otherwise filtered) model would leak back into
    // the prompt as scorecard evidence, and the selector could pick a model
    // it is forbidden to return. Cards with no remaining scores are dropped.
    const scores = matchingEvalScores(
      evalCard.scores,
      candidateModels,
      reasoningEffortByModel,
    );
    if (scores.length === 0) return [];
    return [
      {
        id: evalCard.id,
        name: evalCard.name,
        description: evalCard.description ?? null,
        min_score: evalCard.min_score,
        max_score: evalCard.max_score,
        source: evalCard.source_kind,
        scores: scores.map((score) => ({
          model_id: score.model_id,
          score: score.score,
          notes: score.notes ?? null,
          ...(score.thinking_level ? { thinking_level: score.thinking_level } : {}),
        })),
      },
    ];
  });
}

function matchingEvalScores(
  scores: RouterEvalScore[],
  candidateModels: ReadonlySet<string>,
  reasoningEffortByModel?: ReadonlyMap<string, ReasoningEffort | undefined>,
): RouterEvalScore[] {
  const byModel = new Map<string, RouterEvalScore[]>();
  for (const score of scores) {
    if (!candidateModels.has(score.model_id)) continue;
    const modelScores = byModel.get(score.model_id) ?? [];
    modelScores.push(score);
    byModel.set(score.model_id, modelScores);
  }
  return [...byModel.entries()].flatMap(([model, modelScores]) => {
    const effectiveLevel = reasoningEffortByModel?.has(model)
      ? (reasoningEffortByModel.get(model) ?? "off")
      : null;
    const generic = modelScores.find((score) => score.thinking_level == null);
    if (effectiveLevel) {
      const exact = modelScores.find((score) => score.thinking_level === effectiveLevel);
      const match = exact ?? generic;
      return match ? [match] : [];
    }
    return [generic ?? modelScores[0]];
  });
}
