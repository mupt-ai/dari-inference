import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Plus, Route as RouteIcon } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { listAdminRouterTemplates } from "@/lib/admin";
import type { RouterTemplate } from "@/lib/auth";
import { errorMessage, formatDate } from "@/lib/utils";
import { routerStrategyLabel } from "@/routes/routerModels";

export function RouterTemplatesPanel({ active }: { active: boolean }) {
  const [templates, setTemplates] = useState<RouterTemplate[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!active) return;
    let cancelled = false;
    setTemplates(null);
    setError(null);
    listAdminRouterTemplates()
      .then((items) => {
        if (!cancelled) setTemplates(items);
      })
      .catch((e) => {
        if (!cancelled) setError(errorMessage(e));
      });
    return () => {
      cancelled = true;
    };
  }, [active]);

  return (
    <section hidden={!active}>
      <div className="mb-4 flex items-center justify-between gap-3">
        <p className="text-sm text-muted-foreground">
          Published templates appear in every organization&apos;s Routers tab.
        </p>
        <Button asChild type="button" size="sm" className="shrink-0">
          <Link to="/admin/router-templates/new">
            <Plus className="mr-1 h-4 w-4" />
            Create Template
          </Link>
        </Button>
      </div>

      {error ? (
        <div className="border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {error}
        </div>
      ) : templates === null ? (
        <p className="text-sm text-muted-foreground" aria-live="polite">
          Loading Router Templates…
        </p>
      ) : templates.length === 0 ? (
        <div className="border border-border bg-card p-4">
          <div className="flex items-start gap-3">
            <RouteIcon className="mt-0.5 h-4 w-4 text-brand" />
            <div>
              <h2 className="text-sm font-medium">No Router Templates Yet</h2>
              <p className="mt-1 text-sm text-muted-foreground">
                Create a credential-free router configuration, then publish it
                when it is ready for organizations to copy.
              </p>
            </div>
          </div>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          {templates.map((template) => (
            <Card
              key={template.id}
              className="group relative transition-colors hover:border-brand-dark"
            >
              <Link
                to={`/admin/router-templates/${template.id}`}
                aria-label={`Open ${template.name}`}
                className="absolute inset-0 z-0 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              />
              <CardHeader className="pointer-events-none relative z-10 gap-2 space-y-0 p-4">
                <div className="flex items-start justify-between gap-3">
                  <CardTitle className="truncate text-sm">
                    {template.name}
                  </CardTitle>
                  <span
                    className={`shrink-0 border px-2 py-0.5 text-[11px] ${
                      template.published_at
                        ? "border-brand/40 bg-brand/10 text-brand"
                        : "border-border bg-muted/20 text-muted-foreground"
                    }`}
                  >
                    {template.published_at ? "Published" : "Draft"}
                  </span>
                </div>
                <CardDescription className="line-clamp-2 text-xs">
                  {template.description ?? "No description."}
                </CardDescription>
              </CardHeader>
              <CardContent className="pointer-events-none relative z-10 grid grid-cols-2 gap-x-4 gap-y-1 p-4 pt-0 text-xs text-muted-foreground">
                <TemplateStat label="Models" value={template.enabled_models.length} />
                <TemplateStat label="Evals" value={template.eval_ids.length} />
                <TemplateStat
                  label="Strategy"
                  value={routerStrategyLabel(template.routing_strategy)}
                />
                <TemplateStat label="Updated" value={formatDate(template.updated_at)} />
              </CardContent>
            </Card>
          ))}
        </div>
      )}
    </section>
  );
}

function TemplateStat({
  label,
  value,
}: {
  label: string;
  value: string | number;
}) {
  return (
    <div className="min-w-0">
      <span className="uppercase tracking-widest">{label}</span>{" "}
      <span className="text-foreground">{value}</span>
    </div>
  );
}
