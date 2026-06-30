import { useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";

import type { EvalCsvMissingRouterModel } from "@/lib/evalCsv";

export function EvalCsvMissingRouterModelsWarning({
  missingModels,
  className = "",
  collapsible = false,
  defaultExpanded = true,
}: {
  missingModels: readonly EvalCsvMissingRouterModel[];
  className?: string;
  collapsible?: boolean;
  defaultExpanded?: boolean;
}) {
  const [expanded, setExpanded] = useState(defaultExpanded);

  if (missingModels.length === 0) return null;

  const singleMissingModel = missingModels.length === 1;
  const modelCountLabel = `${missingModels.length} router-available ${
    singleMissingModel ? "model" : "models"
  }`;
  const title = "Missing Router Model Scores.";
  const description = `This scorecard is missing ${modelCountLabel} as the source does not include ${
    singleMissingModel ? "it" : "them"
  } right now.`;

  return (
    <div
      role="status"
      aria-live="polite"
      className={`${className} border border-border bg-muted/20 p-3 text-sm`}
    >
      {collapsible ? (
        <button
          type="button"
          onClick={() => setExpanded((value) => !value)}
          className="grid w-full grid-cols-[auto_1fr] items-center gap-2 text-left"
          aria-expanded={expanded}
        >
          {expanded ? (
            <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
          )}
          <span className="min-w-0">
            <span className="flex min-w-0 items-center gap-1.5 font-medium text-foreground">
              <span>{title}</span>
            </span>
          </span>
        </button>
      ) : (
        <>
          <p className="flex items-center gap-1.5 font-medium text-foreground">
            <span>{title}</span>
          </p>
          <p className="mt-1 text-muted-foreground">{description}</p>
        </>
      )}
      {collapsible ? (
        <div
          className={`grid motion-safe:transition-[grid-template-rows] motion-safe:duration-200 motion-safe:ease-out ${
            expanded ? "grid-rows-[1fr]" : "grid-rows-[0fr]"
          }`}
        >
          <div className="overflow-hidden">
            <div className="ml-[22px] pt-1">
              <p className="text-muted-foreground">{description}</p>
              <MissingModelsList missingModels={missingModels} className="mt-2" />
            </div>
          </div>
        </div>
      ) : (
        <MissingModelsList missingModels={missingModels} className="mt-2" />
      )}
    </div>
  );
}

function MissingModelsList({
  missingModels,
  className,
}: {
  missingModels: readonly EvalCsvMissingRouterModel[];
  className: string;
}) {
  return (
    <ul className={`${className} grid gap-1 md:grid-cols-2`}>
      {missingModels.map((model) => (
        <li key={model.id} className="min-w-0 text-xs text-muted-foreground">
          <code className="font-mono text-foreground">{model.displayName}</code>
          {model.displayName !== model.id ? (
            <span className="ml-1 break-all">({model.id})</span>
          ) : null}
        </li>
      ))}
    </ul>
  );
}
