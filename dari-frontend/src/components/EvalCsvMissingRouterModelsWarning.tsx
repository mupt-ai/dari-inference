import type { EvalCsvMissingRouterModel } from "@/lib/evalCsv";

export function EvalCsvMissingRouterModelsWarning({
  missingModels,
  className = "",
}: {
  missingModels: readonly EvalCsvMissingRouterModel[];
  className?: string;
}) {
  if (missingModels.length === 0) return null;

  const singleMissingModel = missingModels.length === 1;
  const modelCountLabel = `${missingModels.length} router-available ${
    singleMissingModel ? "model" : "models"
  }`;

  return (
    <div
      role="status"
      aria-live="polite"
      className={`${className} border border-brand/50 bg-brand/10 p-3 text-sm`}
    >
      <p className="font-medium text-foreground">Missing router model scores</p>
      <p className="mt-1 text-muted-foreground">
        This scorecard is missing {modelCountLabel} as the source does not
        include {singleMissingModel ? "it" : "them"} right now.
      </p>
      <ul className="mt-2 grid gap-1 md:grid-cols-2">
        {missingModels.map((model) => (
          <li key={model.id} className="min-w-0 text-xs text-muted-foreground">
            <code className="font-mono text-foreground">{model.displayName}</code>
            {model.displayName !== model.id ? (
              <span className="ml-1 break-all">({model.id})</span>
            ) : null}
          </li>
        ))}
      </ul>
    </div>
  );
}
