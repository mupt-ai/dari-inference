import type { JsonObject } from "../types.js";
import { clampedNormal, sampleWithoutReplacement, type Rng } from "../utils/random.js";

// One benchmark's raw scores, as pulled by evals/fetch_evals.ts. `n` is the
// benchmark's task count, used for the binomial standard error when rows
// jitter these values at export time; sources that don't know it (the
// Artificial Analysis API reports only scores) omit it and DEFAULT_EVAL_N
// stands in.
export interface EvalMetric {
  key: string;
  description: string;
  n?: number;
  scores: Record<string, number>;
}

// Typical benchmark task count; at p=0.5 this gives a standard error of
// ~0.035, a plausible noise floor for published scores.
export const DEFAULT_EVAL_N = 200;

export function validateEvals(evals: JsonObject, selectedWorstFirst: readonly string[]): EvalMetric[] {
  const metricsRaw = evals["metrics"];
  if (!Array.isArray(metricsRaw) || metricsRaw.length === 0) {
    throw new Error('Evals file must have a non-empty "metrics" array (see evals/fetch_evals.ts)');
  }
  return metricsRaw.map((metricRaw, index) => {
    if (typeof metricRaw !== "object" || metricRaw === null || Array.isArray(metricRaw)) {
      throw new Error(`Evals metric at index ${index} must be an object`);
    }
    const metric = metricRaw as JsonObject;
    const key = metric["key"];
    if (typeof key !== "string" || key.trim().length === 0) throw new Error(`Evals metric at index ${index} needs a "key" string`);
    const description = metric["description"];
    if (typeof description !== "string" || description.trim().length === 0) {
      throw new Error(`Evals metric "${key}" needs a non-empty "description" of what it measures`);
    }
    const n = metric["n"];
    if (n !== undefined && (typeof n !== "number" || !(n > 0))) {
      throw new Error(`Evals metric "${key}" task count "n" must be a positive number when present`);
    }
    const scoresRaw = metric["scores"];
    if (typeof scoresRaw !== "object" || scoresRaw === null || Array.isArray(scoresRaw)) {
      throw new Error(`Evals metric "${key}" needs a "scores" object mapping provider/model:thinkingLevel to a number`);
    }
    const scores: Record<string, number> = {};
    for (const [modelId, value] of Object.entries(scoresRaw)) {
      if (typeof value !== "number" || !Number.isFinite(value) || value < 0 || value > 1) {
        throw new Error(`Eval "${key}" score for "${modelId}" must be a 0-1 number, got ${JSON.stringify(value)}`);
      }
      scores[modelId] = value;
    }
    const missing = selectedWorstFirst.filter((id) => !(id in scores));
    if (missing.length > 0) throw new Error(`Metric "${key}" is missing eval scores for selected models: ${missing.join(", ")}`);
    // The evals file is shared across runs and may score more configs than
    // one run offers; keep only the selected models' scores. Typos in a
    // selected id still fail the missing-scores check above.
    const selected: Record<string, number> = {};
    for (const id of selectedWorstFirst) selected[id] = scores[id]!;
    return { key: key.trim(), description: description.trim(), ...(n === undefined ? {} : { n }), scores: selected };
  });
}

export interface MetricsPerRowRange {
  min: number;
  max: number;
}

export function sampleMetricCount(range: MetricsPerRowRange, rng: Rng): number {
  return range.min + Math.floor(rng() * (range.max - range.min + 1));
}

export function sampleMetricSubset(metrics: readonly EvalMetric[], count: number, rng: Rng): EvalMetric[] {
  return sampleWithoutReplacement(metrics, count, rng);
}

// Each row shows every sampled metric's score per model, with every raw value
// perturbed within its binomial standard error, so exact score values carry
// no stable identity signal across rows.
export function jitteredRowEvals(
  metrics: readonly EvalMetric[],
  offeredModels: readonly string[],
  rng: Rng,
): Record<string, Record<string, number>> {
  const byModel: Record<string, Record<string, number>> = {};
  for (const modelId of offeredModels) {
    const perMetric: Record<string, number> = {};
    for (const metric of metrics) {
      const raw = metric.scores[modelId];
      if (raw === undefined) throw new Error(`Metric "${metric.key}" has no score for ${modelId}`);
      const stderr = Math.sqrt((raw * (1 - raw)) / (metric.n ?? DEFAULT_EVAL_N));
      const jittered = Math.min(0.99, Math.max(0.01, clampedNormal(raw, stderr, rng)));
      perMetric[metric.key] = Number(jittered.toFixed(3));
    }
    byModel[modelId] = perMetric;
  }
  return byModel;
}

export function evalsSection(metrics: readonly EvalMetric[]): string {
  return [
    "Benchmarks (0-1 pass fraction, higher is better; scores carry sampling noise of roughly one standard error):",
    ...metrics.map((metric) => `- ${metric.key}: ${metric.description}`),
  ].join("\n");
}
