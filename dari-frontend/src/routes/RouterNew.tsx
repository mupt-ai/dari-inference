import { useState, type FormEvent } from "react";
import { Link, useNavigate, useOutletContext } from "react-router-dom";
import { ArrowLeft, ArrowRight, Plus } from "lucide-react";

import {
  RouterModelsKeysSection,
  RouterRoutingSection,
} from "@/components/RouterFormSections";
import { TabButton } from "@/components/TabButton";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { useEvals } from "@/hooks/useEvals";
import { useRouterModelCatalog } from "@/hooks/useRouterModelCatalog";
import {
  createRouter,
  type ProviderKeySource,
  type RoutingStrategy,
} from "@/lib/auth";
import {
  buildHeuristicConfig,
  defaultHeuristicFormState,
  validateHeuristicForm,
} from "@/lib/routerHeuristics";
import type { AppContext } from "@/routes/AppLayout";
import { providersForModels } from "@/routes/routerModels";

const STEPS = [
  { key: "name", label: "Name" },
  { key: "models", label: "Models & Keys" },
  { key: "routing", label: "Routing" },
] as const;

type StepKey = (typeof STEPS)[number]["key"];

export default function RouterNew() {
  const ctx = useOutletContext<AppContext>();
  const navigate = useNavigate();
  const [step, setStep] = useState<StepKey>("name");
  const [name, setName] = useState("Production Router");
  const [models, setModels] = useState<string[]>([]);
  const [providerKeys, setProviderKeys] = useState<Record<string, string>>({});
  const [providerKeySources, setProviderKeySources] = useState<
    Record<string, ProviderKeySource>
  >({});
  const [evalIds, setEvalIds] = useState<string[]>([]);
  const [strategy, setStrategy] = useState<RoutingStrategy>("slm");
  const [heuristic, setHeuristic] = useState(defaultHeuristicFormState());
  const { evals, error: evalsError } = useEvals(ctx.currentOrg.id);
  const [zdr, setZdr] = useState(false);
  const {
    groups: modelGroups,
    error: modelCatalogError,
  } = useRouterModelCatalog(ctx.currentOrg.id);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const providers = providersForModels(models, modelGroups);
  const resolveProviderKeySource = (provider: string): ProviderKeySource =>
    providerKeySources[provider] ?? "managed";
  const resolvedProviderKeySources = Object.fromEntries(
    providers.map((provider) => [provider, resolveProviderKeySource(provider)])
  );
  const missingUserKeyProviders = providers.filter(
    (provider) =>
      resolveProviderKeySource(provider) === "user" &&
      !providerKeys[provider]?.trim()
  );

  const stepIndex = STEPS.findIndex((item) => item.key === step);
  const stepValid: Record<StepKey, boolean> = {
    name: name.trim().length > 0,
    models: models.length > 0 && missingUserKeyProviders.length === 0,
    routing:
      strategy === "slm" || validateHeuristicForm(heuristic, evalIds) === null,
  };
  const canCreate = stepValid.name && stepValid.models && stepValid.routing;

  function handleProviderKeyChange(provider: string, value: string) {
    setProviderKeys((current) => ({ ...current, [provider]: value }));
  }

  function handleProviderKeySourceChange(
    provider: string,
    source: ProviderKeySource
  ) {
    setProviderKeySources((current) => ({ ...current, [provider]: source }));
  }

  function goBack() {
    if (stepIndex > 0) setStep(STEPS[stepIndex - 1].key);
  }

  function goNext() {
    if (stepIndex < STEPS.length - 1 && stepValid[step]) {
      setStep(STEPS[stepIndex + 1].key);
    }
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (step !== "routing") {
      goNext();
      return;
    }
    if (!canCreate) return;
    setCreating(true);
    setError(null);
    try {
      const heuristicConfig =
        strategy === "heuristic"
          ? buildHeuristicConfig(heuristic, evalIds)
          : null;
      const router = await createRouter(ctx.currentOrg.id, {
        name: name.trim(),
        enabled_models: models,
        provider_keys: Object.fromEntries(
          providers
            .filter((provider) => resolveProviderKeySource(provider) === "user")
            .map((provider) => [provider, providerKeys[provider]?.trim() ?? ""])
        ),
        provider_key_sources: resolvedProviderKeySources,
        zdr,
        eval_ids: evalIds,
        routing_strategy: strategy,
        heuristic_config: heuristicConfig ?? undefined,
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

      <form id="router-create-form" onSubmit={handleSubmit} className="contents" />

      <div className="sticky top-0 z-20 -mx-6 mb-4 flex flex-col gap-4 border-b border-border bg-background/95 px-6 py-3 backdrop-blur supports-[backdrop-filter]:bg-background/80 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <h1 className="text-xl font-medium">Create Router</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Step {stepIndex + 1} of {STEPS.length}: {STEPS[stepIndex].label}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {stepIndex > 0 ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={goBack}
              disabled={creating}
            >
              Back
            </Button>
          ) : null}
          {step === "routing" ? (
            <Button
              type="submit"
              form="router-create-form"
              size="sm"
              disabled={creating || !canCreate}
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
          ) : (
            <Button
              type="submit"
              form="router-create-form"
              size="sm"
              disabled={!stepValid[step]}
            >
              Next
              <ArrowRight className="ml-1 h-4 w-4" />
            </Button>
          )}
        </div>
      </div>

      <div className="mb-6 flex gap-6 border-b border-border">
        {STEPS.map((item, index) => (
          <TabButton
            key={item.key}
            active={item.key === step}
            disabled={index > stepIndex}
            onClick={() => {
              if (index < stepIndex) setStep(item.key);
            }}
          >
            {index + 1}. {item.label}
          </TabButton>
        ))}
      </div>

      {step === "name" ? (
        <Input
          form="router-create-form"
          value={name}
          onChange={(event) => setName(event.target.value)}
          placeholder="Router name"
          disabled={creating}
          autoFocus
          className="h-8 max-w-sm px-2 text-sm"
        />
      ) : null}

      {step === "models" ? (
        <RouterModelsKeysSection
          modelGroups={modelGroups}
          modelCatalogError={modelCatalogError}
          models={models}
          onModelsChange={setModels}
          providers={providers}
          providerKeys={providerKeys}
          providerKeySources={resolvedProviderKeySources}
          onProviderKeyChange={handleProviderKeyChange}
          onProviderKeySourceChange={handleProviderKeySourceChange}
          missingUserKeyProviders={missingUserKeyProviders}
          missingKeysAction="continue"
          disabled={creating}
          formId="router-create-form"
        />
      ) : null}

      {step === "routing" ? (
        <div>
          <RouterRoutingSection
            organizationId={ctx.currentOrg.id}
            evals={evals}
            evalsError={evalsError}
            evalIds={evalIds}
            onEvalIdsChange={setEvalIds}
            models={models}
            modelGroups={modelGroups}
            strategy={strategy}
            onStrategyChange={setStrategy}
            heuristic={heuristic}
            onHeuristicChange={setHeuristic}
            disabled={creating}
          />
          <div className="mt-6">
            <h2 className="text-sm font-medium">Data retention</h2>
            <p className="mb-3 mt-1 text-sm text-muted-foreground">
              Control whether Dari stores routed request and response content.
            </p>
            <label className="flex cursor-pointer items-start gap-2.5">
              <Checkbox
                form="router-create-form"
                checked={zdr}
                onChange={(event) => setZdr(event.target.checked)}
                disabled={creating}
                className="mt-0.5"
              />
              <span className="min-w-0 text-sm">
                Zero data retention
                <span className="mt-0.5 block text-xs text-muted-foreground">
                  Don't store request and response content for this router.
                  Token counts and costs are still recorded.
                </span>
              </span>
            </label>
          </div>
          {error && (
            <div className="mt-4 border border-destructive/50 bg-destructive/10 p-3 text-sm">
              {error}
            </div>
          )}
        </div>
      ) : null}
    </div>
  );
}
