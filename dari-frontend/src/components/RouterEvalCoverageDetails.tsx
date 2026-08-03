import type { MissingModelScoreCoverage } from "@/lib/evalScoreCoverage";
import { thinkingLevelLabel } from "@/lib/reasoning";
import { shortModelName } from "@/routes/routerModels";

export function RouterEvalCoverageDetails({
  missing,
  imputationEnabled,
}: {
  missing: readonly MissingModelScoreCoverage[];
  imputationEnabled?: boolean;
}) {
  const unscoredModels = missing.filter((model) => !model.modelHasScores);
  const partiallyScoredModels = missing.filter((model) => model.modelHasScores);
  return (
    <ul className="mt-1.5 space-y-0.5 text-xs text-muted-foreground">
      {unscoredModels.length > 0 ? (
        <li title={unscoredModels.map((model) => model.modelId).join(", ")}>
          <code className="text-foreground">
            {unscoredModels
              .map((model) => shortModelName(model.modelId))
              .join(", ")}
          </code>{" "}
          — no scores in this eval
        </li>
      ) : null}
      {partiallyScoredModels.map((model) => {
        const stillMissing = model.thinkingLevels;
        const imputable = imputationEnabled
          ? model.imputableThinkingLevels
          : [];
        const hasKnown = model.knownLevels.length > 0;
        return (
          <li key={model.modelId} title={model.modelId}>
            <code className="text-foreground">
              {shortModelName(model.modelId)}
            </code>
            {hasKnown ? (
              <> — has scores at {model.knownLevels.map(thinkingLevelLabel).join(", ")}</>
            ) : null}
            {stillMissing.length > 0 ? (
              <>
                {" "}
                · missing {stillMissing.map(thinkingLevelLabel).join(", ")}
              </>
            ) : null}
            {imputable.length > 0 ? (
              <span className="text-brand">
                {" "}
                · {imputable.map(thinkingLevelLabel).join(", ")} interpolated
              </span>
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}
