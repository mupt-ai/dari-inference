import { useState } from "react";
import { ChevronDown } from "lucide-react";

import { HelpTooltip } from "@/components/EvalFormSections";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  assignRouterCodingAgent,
  type CodingAgent,
  type Router,
} from "@/lib/auth";
import {
  applyExperimentalRouter,
  experimentCommand,
  TEMPLATE_AGENTS,
  type ExperimentalRouter,
} from "@/lib/experimentalRouters";
import { CODING_AGENTS } from "@/lib/routerCodingAgents";
import { errorMessage } from "@/lib/utils";

// Templates other organizations published. Using one for an agent copies it
// here, paid with subscriptions first, and moves that agent onto it, as
// `dari <agent> --template <name>` does when the user makes it their default.
// A copy already here is reused as is, keeping how its models are paid for.
export function ExperimentalRouters({
  organizationId,
  templates,
  routers,
  onChanged,
}: {
  organizationId: string;
  templates: readonly ExperimentalRouter[];
  routers: readonly Router[];
  onChanged: () => Promise<void>;
}) {
  const [applying, setApplying] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  if (templates.length === 0) {
    return (
      <p className="text-sm text-muted-foreground">
        No templates yet. Publish one of your routers from its card.
      </p>
    );
  }

  const use = async (template: ExperimentalRouter, agent: CodingAgent) => {
    setError(null);
    setApplying(template.flag);
    try {
      const copy =
        copyOf(routers, template) ??
        (await applyExperimentalRouter(organizationId, template.flag));
      await assignRouterCodingAgent(organizationId, copy.id, agent);
      await onChanged();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setApplying(null);
    }
  };

  return (
    <section>
      {error ? (
        <div className="mb-3 rounded-md border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {error}
        </div>
      ) : null}
      <ul className="divide-y divide-border border border-border">
        {templates.map((template) => {
          // Agents already on this template's copy here.
          const usedBy = copyOf(routers, template)?.coding_agents ?? [];
          return (
            <li
              key={template.flag}
              className="flex flex-col gap-2 p-3 text-sm sm:flex-row sm:items-center sm:justify-between"
            >
              <div className="min-w-0">
                <div className="inline-flex items-center gap-1.5 font-medium">
                  {template.name}
                  {template.description ? (
                    <HelpTooltip label={`About ${template.name}`} compact>
                      {template.description}
                    </HelpTooltip>
                  ) : null}
                </div>
                <div>
                  <code className="text-xs text-muted-foreground">
                    {experimentCommand(template.flag)}
                  </code>
                </div>
              </div>
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="w-fit"
                    disabled={applying !== null}
                  >
                    {applying === template.flag ? "Setting Up…" : "Use For"}
                    <ChevronDown className="ml-1 h-3.5 w-3.5" aria-hidden />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  {TEMPLATE_AGENTS.map(({ value }) => {
                    const label =
                      CODING_AGENTS.find((agent) => agent.value === value)
                        ?.label ?? value;
                    const inUse = usedBy.includes(value);
                    return (
                      <DropdownMenuItem
                        key={value}
                        disabled={inUse}
                        onSelect={() => void use(template, value)}
                      >
                        {inUse ? `${label} (In Use)` : label}
                      </DropdownMenuItem>
                    );
                  })}
                </DropdownMenuContent>
              </DropdownMenu>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function copyOf(
  routers: readonly Router[],
  template: ExperimentalRouter,
): Router | undefined {
  return routers.find(
    (router) => router.client_key === `dari-experiment:${template.flag}`,
  );
}
