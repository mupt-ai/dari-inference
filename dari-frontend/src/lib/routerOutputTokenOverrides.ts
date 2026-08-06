import { REASONING_EFFORTS, type ReasoningEffort } from "./reasoning";

// Per-router expected-output-token overrides, keyed by model then thinking
// level. Sparse: absent models and levels fall back to catalog metadata.
export type OutputTokenOverrides = Record<
  string,
  Partial<Record<ReasoningEffort, number>>
>;

// Six digits, matching the backend's ROUTER_OUTPUT_TOKEN_OVERRIDE_MAX.
export const OUTPUT_TOKEN_OVERRIDE_MAX = 999_999;

// Applies one cell edit. An empty (or zero) input clears the override so the
// catalog default shows through; other non-numeric input is ignored.
export function setOutputTokenOverride(
  value: OutputTokenOverrides,
  modelId: string,
  level: ReasoningEffort,
  raw: string,
): OutputTokenOverrides {
  const trimmed = raw.trim();
  if (trimmed === "" || trimmed === "0") {
    const levels = { ...value[modelId] };
    delete levels[level];
    return { ...value, [modelId]: levels };
  }
  if (!/^\d+$/.test(trimmed)) return value;
  const parsed = Math.min(Number.parseInt(trimmed, 10), OUTPUT_TOKEN_OVERRIDE_MAX);
  if (parsed <= 0) return value;
  return { ...value, [modelId]: { ...value[modelId], [level]: parsed } };
}

export function addOutputTokenOverrideRow(
  value: OutputTokenOverrides,
  modelId: string,
): OutputTokenOverrides {
  if (modelId in value) return value;
  return { ...value, [modelId]: {} };
}

export function removeOutputTokenOverrideRow(
  value: OutputTokenOverrides,
  modelId: string,
): OutputTokenOverrides {
  if (!(modelId in value)) return value;
  const next = { ...value };
  delete next[modelId];
  return next;
}

// Mirrors backend normalization: keep enabled models, enabled levels, and
// positive integers; drop rows left empty. Level keys keep canonical order so
// serialized payloads compare stably.
export function prunedOutputTokenOverrides(
  value: OutputTokenOverrides,
  models: string[],
  modelThinkingLevels: Record<string, ReasoningEffort[]>,
): OutputTokenOverrides {
  const pruned: OutputTokenOverrides = {};
  for (const modelId of models) {
    const levels = value[modelId];
    if (!levels) continue;
    const enabled = new Set(modelThinkingLevels[modelId] ?? []);
    const kept: Partial<Record<ReasoningEffort, number>> = {};
    for (const level of REASONING_EFFORTS) {
      const tokens = levels[level];
      if (
        tokens === undefined ||
        !enabled.has(level) ||
        !Number.isInteger(tokens) ||
        tokens <= 0 ||
        tokens > OUTPUT_TOKEN_OVERRIDE_MAX
      ) {
        continue;
      }
      kept[level] = tokens;
    }
    if (Object.keys(kept).length > 0) pruned[modelId] = kept;
  }
  return pruned;
}

export function outputTokenOverridesEqual(
  a: OutputTokenOverrides,
  b: OutputTokenOverrides,
): boolean {
  const aModels = Object.keys(a).sort();
  const bModels = Object.keys(b).sort();
  if (aModels.length !== bModels.length) return false;
  return aModels.every((modelId, index) => {
    if (modelId !== bModels[index]) return false;
    const aLevels = a[modelId];
    const bLevels = b[modelId];
    return (
      REASONING_EFFORTS.every((level) => aLevels[level] === bLevels?.[level])
    );
  });
}

export function addableOverrideModels(
  models: string[],
  value: OutputTokenOverrides,
): string[] {
  return models.filter((modelId) => !(modelId in value));
}
