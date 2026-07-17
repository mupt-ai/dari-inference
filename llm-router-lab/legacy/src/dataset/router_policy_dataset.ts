import type { Message } from "@earendil-works/pi-ai";
import type { ModelRef } from "../types.js";
import type { EvalMetric, MetricsPerRowRange } from "./router_evals.js";
import { evalsSection, jitteredRowEvals, sampleMetricCount, sampleMetricSubset } from "./router_evals.js";
import {
  assertDistinctModelConfigs,
  buildUserPrompt,
  modelMatchKey,
  modelMatchKeyOfId,
  renderTranscriptFully,
  weakestPassingLabel,
  type RouterDatasetContext,
  type RouterDatasetDecision,
} from "./router_sft_dataset.js";

export interface RouterPolicyDecision extends RouterDatasetDecision {
  verification?: {
    schemaVersion?: number;
    sourceDecisionId?: string;
    verificationRuns?: string[];
  };
}

export interface CandidateOutcome {
  modelId: string;
  costRung: number;
  attempts: number;
  passes: number;
  passRate: number;
}

export interface RouterPolicyRow {
  messages: [{ role: "system"; content: string }, { role: "user"; content: string }];
  outcomes: CandidateOutcome[];
  meta: {
    decisionId: string;
    taskId: string;
    turn: number;
    offeredModels: string[];
    referenceLabel?: string;
    variant: "full" | "subset";
    evalMetrics: string[];
    hard: boolean;
    forced: boolean;
    promptChars: number;
  };
}

export const ROUTER_POLICY_SYSTEM_PROMPT = [
  "You are a reliability-first model router for a coding agent.",
  "Read the complete visible agent trace and choose exactly one of the available models.",
  "Prefer a cheaper model only when it is sufficiently likely to finish the task successfully.",
  "Return only the exact model id from the available models list.",
].join(" ");

export function samplePolicyOfferedVariants(options: {
  selectedWorstFirst: readonly string[];
  subsetsPerDecision: number;
  requiredModel?: string;
  rng: () => number;
}): Array<{ offeredModels: string[]; variant: "full" | "subset" }> {
  const selected = [...options.selectedWorstFirst];
  if (selected.length < 2) return [];
  if (options.requiredModel && !selected.includes(options.requiredModel)) {
    throw new Error(`required model is not selected: ${options.requiredModel}`);
  }
  const variants: Array<{ offeredModels: string[]; variant: "full" | "subset" }> = [
    { offeredModels: selected, variant: "full" },
  ];
  const seen = new Set([selected.join("|")]);
  for (let produced = 0; produced < options.subsetsPerDecision; produced += 1) {
    let subset: string[] | undefined;
    for (let attempt = 0; attempt < 30; attempt += 1) {
      const sampled = selected.filter(
        (model) => model === options.requiredModel || options.rng() < 0.5,
      );
      if (sampled.length < 2 || sampled.length === selected.length) continue;
      const key = sampled.join("|");
      if (seen.has(key)) continue;
      seen.add(key);
      subset = sampled;
      break;
    }
    if (!subset) break;
    variants.push({ offeredModels: subset, variant: "subset" });
  }
  return variants;
}

export function candidateOutcomes(options: {
  sourceDecision: RouterDatasetDecision;
  selectedWorstFirst: readonly string[];
  observationsByModelKey: ReadonlyMap<string, readonly boolean[]>;
}): CandidateOutcome[] {
  const { sourceDecision } = options;
  assertDistinctModelConfigs(options.selectedWorstFirst);
  const selectedByKey = new Map(options.selectedWorstFirst.map((id) => [modelMatchKeyOfId(id), id]));
  const sourceCandidates = new Map(
    sourceDecision.candidates.map((candidate) => [modelMatchKey(candidate.model), candidate]),
  );
  const outcomes: CandidateOutcome[] = [];
  for (let index = 0; index < options.selectedWorstFirst.length; index += 1) {
    const configuredId = options.selectedWorstFirst[index] as string;
    const key = modelMatchKeyOfId(configuredId);
    const candidate = sourceCandidates.get(key);
    if (!candidate || selectedByKey.get(key) !== configuredId) continue;
    const observations = options.observationsByModelKey.get(key);
    if (!observations || observations.length === 0) continue;
    const attempts = observations.length;
    const passes = observations.filter(Boolean).length;
    const costRung = index + 1;
    outcomes.push({ modelId: configuredId, costRung, attempts, passes, passRate: passes / attempts });
  }
  return outcomes;
}

export function buildPolicyRowsForDecision(options: {
  decision: RouterPolicyDecision;
  sourceDecision: RouterDatasetDecision;
  context: RouterDatasetContext;
  transcriptMessages: readonly Message[];
  selectedWorstFirst: readonly string[];
  observationsByModelKey: ReadonlyMap<string, readonly boolean[]>;
  forcedFallbackModel?: string;
  evalMetrics: readonly EvalMetric[];
  metricsPerRow: MetricsPerRowRange;
  subsetsPerDecision: number;
  rng: () => number;
}): RouterPolicyRow[] {
  if (!["usable", "all_failed"].includes(options.decision.label.labelStatus)) return [];
  const outcomes = candidateOutcomes(options);
  if (outcomes.length < 2) return [];
  const present = outcomes.map((outcome) => outcome.modelId);
  const anyObservedPass = outcomes.some((outcome) => outcome.passes > 0);
  const hard = outcomes[0]?.costRung === 1 && outcomes[0].passes === 0 && anyObservedPass;
  const forced = !anyObservedPass;
  if (forced && options.forcedFallbackModel && !present.includes(options.forcedFallbackModel)) {
    throw new Error(`forced fallback has no official outcome: ${options.forcedFallbackModel}`);
  }
  const variants = samplePolicyOfferedVariants({
    selectedWorstFirst: present,
    subsetsPerDecision: options.subsetsPerDecision,
    ...(forced && options.forcedFallbackModel ? { requiredModel: options.forcedFallbackModel } : {}),
    rng: options.rng,
  });
  const transcript = renderTranscriptFully(options.transcriptMessages);
  const passingKeys = new Set((options.decision.label.passingModels ?? []).map(modelMatchKey));
  const passingModels = new Set(present.filter((id) => passingKeys.has(modelMatchKeyOfId(id))));
  if (forced && options.forcedFallbackModel) passingModels.add(options.forcedFallbackModel);

  return variants.map((variant) => {
    const rowOutcomes = variant.offeredModels.map((id) => outcomes.find((outcome) => outcome.modelId === id) as CandidateOutcome);
    const referenceLabel = weakestPassingLabel(variant.offeredModels, passingModels);
    const rowMetrics = sampleMetricSubset(
      options.evalMetrics,
      sampleMetricCount(options.metricsPerRow, options.rng),
      options.rng,
    );
    const userPrompt = buildUserPrompt({
      offeredModels: variant.offeredModels,
      evals: jitteredRowEvals(rowMetrics, variant.offeredModels, options.rng),
      evalsSection: evalsSection(rowMetrics),
      context: options.context,
      transcript,
    }).replace(
      "Which is the weakest model that will still succeed from here?",
      "Which available model should handle the next step? Return only its exact model id.",
    );
    return {
      messages: [
        { role: "system", content: ROUTER_POLICY_SYSTEM_PROMPT },
        { role: "user", content: userPrompt },
      ],
      outcomes: rowOutcomes,
      meta: {
        decisionId: options.decision.decisionId,
        taskId: options.decision.taskId,
        turn: options.decision.turn,
        offeredModels: variant.offeredModels,
        ...(referenceLabel === undefined ? {} : { referenceLabel }),
        variant: variant.variant,
        evalMetrics: rowMetrics.map((metric) => metric.key),
        hard,
        forced,
        promptChars: ROUTER_POLICY_SYSTEM_PROMPT.length + userPrompt.length,
      },
    };
  });
}
