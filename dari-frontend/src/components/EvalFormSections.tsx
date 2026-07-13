import type { ReactNode } from "react";
import { CircleHelp } from "lucide-react";

import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";

export function EvalSectionHeader({
  title,
  description,
  help,
  compact = false,
}: {
  title: string;
  description?: string;
  help?: ReactNode;
  compact?: boolean;
}) {
  return (
    <div className={compact ? "mb-2" : "mb-4 min-h-8"}>
      <h2 className="inline-flex items-center gap-1.5 text-base font-medium">
        <span>{title}</span>
        {help ? <HelpTooltip label={`${title} Help`}>{help}</HelpTooltip> : null}
      </h2>
      {description ? (
        <p className="mt-1 text-xs text-muted-foreground">{description}</p>
      ) : null}
    </div>
  );
}

export function EvalScoreRangeLabel({ children }: { children: ReactNode }) {
  const label = typeof children === "string" ? `${children} Help` : "Score Range Help";
  return (
    <span className="inline-flex items-center gap-1.5">
      <span>{children}</span>
      <HelpTooltip label={label}>Higher scores are better.</HelpTooltip>
    </span>
  );
}

export function HelpTooltip({
  children,
  label,
}: {
  children: ReactNode;
  label: string;
}) {
  return (
    <TooltipProvider delayDuration={150}>
      <Tooltip>
        <TooltipTrigger asChild>
          <span
            tabIndex={0}
            aria-label={label}
            className="inline-flex h-4 w-4 cursor-help items-center justify-center text-muted-foreground hover:text-foreground"
          >
            <CircleHelp className="h-3.5 w-3.5" aria-hidden="true" />
          </span>
        </TooltipTrigger>
        <TooltipContent
          side="top"
          className="max-w-xs border-border bg-card text-card-foreground"
        >
          {children}
        </TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
}
