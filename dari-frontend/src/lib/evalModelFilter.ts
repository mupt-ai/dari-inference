import type { EvalSummary, RouterModel } from "./auth";
import {
  REASONING_EFFORTS,
  isReasoningEffort,
  type ReasoningEffort,
} from "./reasoning";

/** Selected model id -> thinking levels; an empty list matches any level. */
export type EvalModelFilter = Record<string, ReasoningEffort[]>;

export type EvalFilterModel = {
  id: string;
  /** The id without its provider prefix when the group already names it. */
  label: string;
  /** Thinking levels this model is scored at in any visible eval. */
  thinkingLevels: ReasoningEffort[];
  evalCount: number;
};

export type EvalFilterModelGroup = {
  key: string;
  label: string;
  models: EvalFilterModel[];
};

const YOUR_MODELS_KEY = "__your__";
const OTHER_MODELS_KEY = "__other__";
const MODEL_PARAM = "model";

/** An eval matches when it scores every selected model, at any selected level. */
export function evalMatchesModelFilter(
  item: EvalSummary,
  filter: EvalModelFilter,
): boolean {
  return Object.entries(filter).every(([modelId, levels]) => {
    const scored = item.models.find((model) => model.model_id === modelId);
    if (!scored) return false;
    return (
      levels.length === 0 ||
      levels.some((level) => scored.thinking_levels.includes(level))
    );
  });
}

/**
 * Models scored by any eval: the org's own models first, then one group per
 * id prefix, named for its maker as the catalog names it, then ids without a
 * prefix.
 */
export function buildEvalFilterModelGroups(
  evals: EvalSummary[],
  catalogModels: readonly RouterModel[],
): EvalFilterModelGroup[] {
  const customModelIds = new Set(
    catalogModels.filter((model) => model.custom).map((model) => model.id),
  );
  const makers = new Map(
    catalogModels.map((model) => [model.id.split("/", 1)[0], model.maker]),
  );
  const scored = new Map<string, { levels: Set<string>; evalCount: number }>();
  for (const item of evals) {
    for (const model of item.models) {
      const entry = scored.get(model.model_id) ?? {
        levels: new Set<string>(),
        evalCount: 0,
      };
      for (const level of model.thinking_levels) entry.levels.add(level);
      entry.evalCount += 1;
      scored.set(model.model_id, entry);
    }
  }

  const groups = new Map<string, EvalFilterModelGroup>();
  for (const [id, { levels, evalCount }] of scored) {
    const hasPrefix = id.includes("/");
    const key = customModelIds.has(id)
      ? YOUR_MODELS_KEY
      : hasPrefix
        ? id.split("/", 1)[0]
        : OTHER_MODELS_KEY;
    const group = groups.get(key) ?? {
      key,
      label:
        key === YOUR_MODELS_KEY
          ? "Your Models"
          : key === OTHER_MODELS_KEY
            ? "Other Models"
            : (makers.get(key) ?? key),
      models: [],
    };
    group.models.push({
      id,
      label:
        key === YOUR_MODELS_KEY || !hasPrefix
          ? id
          : id.slice(id.indexOf("/") + 1),
      thinkingLevels: REASONING_EFFORTS.filter((level) => levels.has(level)),
      evalCount,
    });
    groups.set(key, group);
  }

  const rank = (group: EvalFilterModelGroup) =>
    group.key === YOUR_MODELS_KEY ? 0 : group.key === OTHER_MODELS_KEY ? 2 : 1;
  return [...groups.values()]
    .map((group) => ({
      ...group,
      models: group.models.sort((a, b) => a.id.localeCompare(b.id)),
    }))
    .sort(
      (a, b) => rank(a) - rank(b) || a.label.localeCompare(b.label),
    );
}

// The URL uses the same `model=<id>[:<level>,<level>]` format as the API and
// CLI. Model ids are free-form, so a suffix only counts as thinking levels
// when every entry is a known level.
export function parseEvalModelFilter(params: URLSearchParams): EvalModelFilter {
  const filter: EvalModelFilter = {};
  for (const value of params.getAll(MODEL_PARAM)) {
    const separator = value.lastIndexOf(":");
    const levels = value.slice(separator + 1).split(",");
    if (separator > 0 && levels.every(isReasoningEffort)) {
      filter[value.slice(0, separator)] = levels;
    } else if (value) {
      filter[value] = [];
    }
  }
  return filter;
}

export function withEvalModelFilter(
  params: URLSearchParams,
  filter: EvalModelFilter,
): URLSearchParams {
  const next = new URLSearchParams(params);
  next.delete(MODEL_PARAM);
  for (const [modelId, levels] of Object.entries(filter)) {
    next.append(
      MODEL_PARAM,
      levels.length > 0 ? `${modelId}:${levels.join(",")}` : modelId,
    );
  }
  return next;
}
