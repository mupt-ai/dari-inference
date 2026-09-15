import type { ReactNode } from "react";
import { CircleHelp } from "lucide-react";

import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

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
  compact = false,
}: {
  children: ReactNode;
  label: string;
  // Sized for the 11px uppercase field labels rather than body text.
  compact?: boolean;
}) {
  return (
    <TooltipProvider delayDuration={150}>
      <Tooltip>
        <TooltipTrigger asChild>
          <span
            tabIndex={0}
            aria-label={label}
            className={cn(
              "inline-flex cursor-help items-center justify-center text-muted-foreground hover:text-foreground",
              compact ? "h-3 w-3" : "h-4 w-4",
            )}
          >
            <CircleHelp className={compact ? "h-3 w-3" : "h-3.5 w-3.5"} aria-hidden="true" />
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
