import { useMemo } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { TriangleAlert, X } from "lucide-react";

import {
  DIALOG_CONTENT_CLASS,
  DIALOG_OVERLAY_CLASS,
} from "@/components/ui/dialog-classes";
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

  const modelCount = new Set(
    missingCoverage.flatMap((item) => item.models.map((model) => model.modelId)),
  ).size;

  return (
    <DialogPrimitive.Root>
      <DialogPrimitive.Trigger asChild>
        <button
          type="button"
          className="mt-3 inline-flex items-center gap-1.5 text-xs text-brand underline-offset-2 transition-colors hover:underline focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          <TriangleAlert className="h-3.5 w-3.5" aria-hidden="true" />
          <span role="status" aria-live="polite">
            Missing Eval Score Coverage — {missingCoverage.length}{" "}
            {missingCoverage.length === 1 ? "Eval" : "Evals"}, {modelCount}{" "}
            {modelCount === 1 ? "Model" : "Models"}
          </span>
        </button>
      </DialogPrimitive.Trigger>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={DIALOG_OVERLAY_CLASS} />
        <DialogPrimitive.Content
          aria-describedby={undefined}
          className={`${DIALOG_CONTENT_CLASS} max-w-lg border border-border`}
        >
          <div className="flex items-start justify-between gap-3">
            <DialogPrimitive.Title className="text-base font-medium text-foreground">
              Missing Eval Score Coverage
            </DialogPrimitive.Title>
            <DialogPrimitive.Close
              aria-label="Close"
              className="text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </DialogPrimitive.Close>
          </div>
          <div className="mt-3 max-h-96 overflow-y-auto">
            <RouterEvalScoreCoverageDetails
              missingCoverage={missingCoverage}
              evalNames={evalNames}
            />
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

export function RouterEvalScoreCoverageDetails({
  missingCoverage,
  evalNames,
}: {
  missingCoverage: readonly MissingEvalScoreCoverage[];
  evalNames: Readonly<Record<string, string>>;
}) {
  return (
    <div className="space-y-3 text-xs">
      <p className="text-muted-foreground">
        These enabled model and thinking-level combinations do not have a score
        in the affected eval. A generic “Any” score covers every thinking level.
        Heuristic routing treats missing scores as the lowest score.
      </p>
      {missingCoverage.map((item) => {
        const unscoredModels = item.models.filter(
          (model) => !model.modelHasScores,
        );
        const partiallyScoredModels = item.models.filter(
          (model) => model.modelHasScores,
        );
        return (
          <section
            key={item.evalId}
            className="min-w-0 border-l border-brand/40 pl-3"
          >
            <p className="truncate font-medium text-foreground">
              {evalNames[item.evalId] ?? item.evalId}
            </p>
            <ul className="mt-1 space-y-1 text-muted-foreground">
              {unscoredModels.length > 0 ? (
                <li title={unscoredModels.map((model) => model.modelId).join(", ")}>
                  No Model Scores —{" "}
                  <code className="text-foreground">
                    {unscoredModels
                      .map((model) => shortModelName(model.modelId))
                      .join(", ")}
                  </code>
                </li>
              ) : null}
              {partiallyScoredModels.map((model) => (
                <li key={model.modelId} title={model.modelId}>
                  <code className="text-foreground">
                    {shortModelName(model.modelId)}
                  </code>{" "}
                  — Missing{" "}
                  {model.thinkingLevels.map(thinkingLevelLabel).join(", ")}
                </li>
              ))}
            </ul>
          </section>
        );
      })}
    </div>
  );
}
