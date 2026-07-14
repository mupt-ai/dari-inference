import { useMemo } from "react";

import { useEvalScoreCoverage } from "@/hooks/useEvalScoreCoverage";
import type { EvalSummary } from "@/lib/auth";
import {
  missingEvalScoreCoverage,
  type MissingEvalScoreCoverage,
} from "@/lib/evalScoreCoverage";
import {
  thinkingLevelLabel,
  type ReasoningEffort,
} from "@/lib/reasoning";
import { shortModelName } from "@/routes/routerModels";

export function RouterEvalScoreCoverage({
  organizationId,
  evals,
  evalIds,
  modelThinkingLevels,
}: {
  organizationId: string;
  evals: EvalSummary[];
  evalIds: string[];
  modelThinkingLevels: Record<string, ReasoningEffort[]>;
}) {
  const { scoreCoverage, error } = useEvalScoreCoverage(
    organizationId,
    evalIds,
    evalIds.length > 0,
  );
  const missingCoverage = useMemo(
    () =>
      scoreCoverage === null
        ? []
        : missingEvalScoreCoverage(
            evalIds,
            scoreCoverage,
            modelThinkingLevels,
          ),
    [evalIds, modelThinkingLevels, scoreCoverage],
  );
  const evalNames = useMemo(
    () => Object.fromEntries(evals.map((item) => [item.id, item.name])),
    [evals],
  );

  if (error) {
    return (
      <p className="mt-3 text-xs text-destructive">
        Could not load eval score coverage: {error}
      </p>
    );
  }
  if (scoreCoverage === null) {
    return (
      <p className="mt-3 text-xs text-muted-foreground" aria-live="polite">
        Checking Eval Score Coverage…
      </p>
    );
  }

  return (
    <RouterEvalScoreCoverageWarning
      missingCoverage={missingCoverage}
      evalNames={evalNames}
    />
  );
}

export function RouterEvalScoreCoverageWarning({
  missingCoverage,
  evalNames,
}: {
  missingCoverage: readonly MissingEvalScoreCoverage[];
  evalNames: Readonly<Record<string, string>>;
}) {
  if (missingCoverage.length === 0) return null;

  return (
    <div
      role="status"
      aria-live="polite"
      className="mt-3 border border-brand/40 bg-brand/10 p-3 text-sm"
    >
      <p className="font-medium text-foreground">Missing Eval Score Coverage</p>
      <p className="mt-1 text-xs text-muted-foreground">
        These enabled model and thinking-level combinations do not have a score
        in the affected eval. A generic “Any” score covers every thinking level.
        Heuristic routing treats missing scores as the lowest score.
      </p>
      <div className="mt-3 grid gap-3 md:grid-cols-2">
        {missingCoverage.map((item) => (
          <section
            key={item.evalId}
            className="min-w-0 border-l border-brand/40 pl-3"
          >
            <p className="truncate text-xs font-medium text-foreground">
              {evalNames[item.evalId] ?? item.evalId}
            </p>
            <ul className="mt-1 space-y-1">
              {item.models.map((model) => (
                <li
                  key={model.modelId}
                  title={model.modelId}
                  className="text-xs text-muted-foreground"
                >
                  <code className="text-foreground">
                    {shortModelName(model.modelId)}
                  </code>{" "}
                  — {model.modelHasScores ? "Missing " : "No Model Scores"}
                  {model.modelHasScores
                    ? model.thinkingLevels.map(thinkingLevelLabel).join(", ")
                    : null}
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
    </div>
  );
}
