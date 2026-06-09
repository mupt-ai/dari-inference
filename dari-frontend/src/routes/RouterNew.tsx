import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useOutletContext } from "react-router-dom";
import { ArrowLeft, Plus } from "lucide-react";

import { RouterEvalChecklist } from "@/components/RouterEvalChecklist";
import {
  RouterProviderKeysFields,
  RouterSectionHeader,
} from "@/components/RouterFormSections";
import { RouterModelChecklist } from "@/components/RouterModelChecklist";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import { useRouterModelCatalog } from "@/hooks/useRouterModelCatalog";
import {
  createRouter,
  listEvals,
  type EvalSummary,
  type ProviderKeySource,
} from "@/lib/auth";
import type { AppContext } from "@/routes/AppLayout";
import { providerLabel, providersForModels } from "@/routes/routerModels";

export default function RouterNew() {
  const ctx = useOutletContext<AppContext>();
  const navigate = useNavigate();
  const [name, setName] = useState("Production Router");
  const [models, setModels] = useState<string[]>([]);
  const [providerKeys, setProviderKeys] = useState<Record<string, string>>({});
  const [providerKeySources, setProviderKeySources] = useState<
    Record<string, ProviderKeySource>
  >({});
  const [evals, setEvals] = useState<EvalSummary[] | null>(null);
  const [evalIds, setEvalIds] = useState<string[]>([]);
  const [evalsError, setEvalsError] = useState<string | null>(null);
  const {
    groups: modelGroups,
    error: modelCatalogError,
  } = useRouterModelCatalog(ctx.currentOrg.id);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    listEvals(ctx.currentOrg.id)
      .then((items) => {
        if (!cancelled) setEvals(items);
      })
      .catch((e) => {
        if (!cancelled) setEvalsError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentOrg.id]);

  const providers = providersForModels(models, modelGroups);
  const resolveProviderKeySource = (provider: string): ProviderKeySource =>
    providerKeySources[provider] ?? "managed";
  const missingUserKeyProviders = providers.filter(
    (provider) =>
      resolveProviderKeySource(provider) === "user" &&
      !providerKeys[provider]?.trim()
  );
  const missingUserProviderKeys = missingUserKeyProviders.length > 0;

  function handleProviderKeyChange(provider: string, value: string) {
    setProviderKeys((current) => ({ ...current, [provider]: value }));
  }

  function handleProviderKeySourceChange(
    provider: string,
    source: ProviderKeySource
  ) {
    setProviderKeySources((current) => ({ ...current, [provider]: source }));
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!name.trim() || models.length === 0 || missingUserProviderKeys) return;
    setCreating(true);
    setError(null);
    try {
      const router = await createRouter(ctx.currentOrg.id, {
        name: name.trim(),
        enabled_models: models,
        provider_keys: Object.fromEntries(
          providers
            .filter((provider) => resolveProviderKeySource(provider) === "user")
            .map((provider) => [provider, providerKeys[provider]?.trim() ?? ""])
        ),
        provider_key_sources: Object.fromEntries(
          providers.map((provider) => [provider, resolveProviderKeySource(provider)])
        ),
        eval_ids: evalIds,
      });
      navigate(`/routers/${router.id}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setCreating(false);
    }
  }

  return (
    <div className="px-6 py-6">
      <Link to="/routers" className="mb-4 inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="h-4 w-4" />
        Routers
      </Link>

      <form id="router-settings-form" onSubmit={handleSubmit} className="contents" />

      <div className="sticky top-0 z-20 -mx-6 mb-6 flex flex-col gap-4 border-b border-border bg-background/95 px-6 py-3 backdrop-blur supports-[backdrop-filter]:bg-background/80 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <h1 className="text-xl font-medium">Create Router</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Select models and choose Managed keys or your own provider keys for router traffic.
          </p>
        </div>
        <Button
          type="submit"
          form="router-settings-form"
          size="sm"
          disabled={
            creating || !name.trim() || models.length === 0 || missingUserProviderKeys
          }
          className="w-fit shrink-0"
        >
          {creating ? (
            "Creating…"
          ) : (
            <>
              <Plus className="mr-1 h-4 w-4" />
              Create
            </>
          )}
        </Button>
      </div>

      <div>
        <RouterSectionHeader title="Settings" description="Name this router." />
        <Input
          form="router-settings-form"
          value={name}
          onChange={(event) => setName(event.target.value)}
          placeholder="Router name"
          disabled={creating}
          className="h-8 px-2 text-sm"
        />

        <Separator className="my-6" />

        <RouterSectionHeader
          title="Models"
          description="Choose the models this router can serve."
        />
        {modelCatalogError ? (
          <div className="border border-destructive/50 bg-destructive/10 p-3 text-sm">
            {modelCatalogError}
          </div>
        ) : modelGroups === null ? (
          <p className="text-sm text-muted-foreground" aria-live="polite">
            Loading models…
          </p>
        ) : (
          <RouterModelChecklist
            groups={modelGroups}
            value={models}
            onChange={setModels}
            disabled={creating}
          />
        )}

        <Separator className="my-6" />

        <RouterSectionHeader
          title="Evals"
          description="Attach benchmark scorecards as routing evidence. Only rows whose model_id matches an enabled model are used."
        />
        {evalsError ? (
          <div className="border border-destructive/50 bg-destructive/10 p-3 text-sm">
            {evalsError}
          </div>
        ) : evals === null ? (
          <p className="text-sm text-muted-foreground" aria-live="polite">
            Loading evals…
          </p>
        ) : (
          <RouterEvalChecklist
            evals={evals}
            value={evalIds}
            onChange={setEvalIds}
            disabled={creating}
          />
        )}

        <Separator className="my-6" />

        <RouterSectionHeader
          title="Keys"
          description="Use Managed keys or bring your own provider key for each enabled provider. Your keys are stored encrypted and scoped to this router."
        />
        <RouterProviderKeysFields
          providers={providers}
          providerKeys={providerKeys}
          providerKeySources={providerKeySources}
          onProviderKeyChange={handleProviderKeyChange}
          onProviderKeySourceChange={handleProviderKeySourceChange}
          disabled={creating}
          formId="router-settings-form"
        />
        {missingUserProviderKeys ? (
          <p className="mt-3 text-xs text-destructive">
            Add keys for {formatProviderNames(missingUserKeyProviders)} to create
            this router.
          </p>
        ) : null}

        {error && (
          <div className="mt-4 border border-destructive/50 bg-destructive/10 p-3 text-sm">
            {error}
          </div>
        )}
      </div>
    </div>
  );
}

function formatProviderNames(providers: string[]): string {
  return providers.map(providerLabel).join(", ");
}
