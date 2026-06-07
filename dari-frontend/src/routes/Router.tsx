import { useEffect, useState } from "react";
import { Link, useOutletContext } from "react-router-dom";
import { Plus } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { listRouters, type Router as ModelRouter } from "@/lib/auth";
import type { AppContext } from "@/routes/AppLayout";
import { providerLabel } from "@/routes/routerModels";

export default function Router() {
  const ctx = useOutletContext<AppContext>();
  const [routers, setRouters] = useState<ModelRouter[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    listRouters(ctx.currentOrg.id)
      .then((items) => {
        if (!cancelled) setRouters(items);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentOrg.id]);

  return (
    <div className="px-6 py-6">
      <div className="mb-6 flex items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-medium">Routers</h1>
          <p className="mt-1 text-sm text-muted-foreground">Model routers for {ctx.currentOrg.name}.</p>
        </div>
        {routers && routers.length > 0 ? (
          <Button asChild type="button" variant="outline" size="sm" className="shrink-0 bg-white text-black hover:bg-white/90">
            <Link to="/routers/new">
              <Plus className="mr-1 h-4 w-4" />
              Create Router
            </Link>
          </Button>
        ) : null}
      </div>

      {error && <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm">{error}</div>}

      {routers === null && !error ? (
        <div className="text-sm text-muted-foreground">loading…</div>
      ) : routers && routers.length === 0 ? (
        <EmptyState />
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          {routers?.map((router) => (
            <Card key={router.id} className="group relative transition-colors hover:border-brand-dark hover:[&_[data-card-title]]:text-brand-dark">
              <Link to={`/routers/${router.id}`} aria-label={`Open ${router.name}`} className="absolute inset-0 z-0 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring" />
              <CardHeader className="pointer-events-none relative z-10 flex flex-col gap-1.5 space-y-0">
                <CardTitle data-card-title>{router.name}</CardTitle>
                <CardDescription>created {formatDate(router.created_at)}</CardDescription>
              </CardHeader>
              <CardContent className="pointer-events-none relative z-10 flex flex-col gap-1 text-xs text-muted-foreground">
                <div><span className="uppercase tracking-widest">id</span> <code className="text-foreground">{router.id}</code></div>
                <div><span className="uppercase tracking-widest">models</span> <span className="text-foreground">{router.enabled_models.length}</span></div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="uppercase tracking-widest">providers</span>
                  {router.providers.map((provider) => (
                    <span key={provider} className="rounded border border-border bg-muted/40 px-1.5 py-0.5 text-[11px] text-foreground">
                      {providerLabel(provider)} · {router.provider_key_sources[provider] === "managed" ? "Managed" : "BYOK"}
                    </span>
                  ))}
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}

function EmptyState() {
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-col gap-4 border border-destructive/50 bg-destructive/10 p-4">
        <div className="space-y-1">
          <h3 className="text-sm font-medium">Create a Router</h3>
          <p className="text-sm text-muted-foreground">
            Create a model router, select the models it can use, and choose Managed or BYOK provider keys.
          </p>
        </div>
        <Button asChild type="button" size="sm" className="w-fit shrink-0">
          <Link to="/routers/new">
            <Plus className="mr-1 h-4 w-4" />
            Create Router
          </Link>
        </Button>
      </div>
    </div>
  );
}

function formatDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}
