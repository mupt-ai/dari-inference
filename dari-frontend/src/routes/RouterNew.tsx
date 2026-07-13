import { useMemo, useState, type FormEvent } from "react";
import { Link, useNavigate, useOutletContext } from "react-router-dom";
import { ArrowLeft, ArrowRight, Plus } from "lucide-react";

import {
  RouterModelsKeysSection,
  RouterRoutingSection,
} from "@/components/RouterFormSections";
import { TabButton } from "@/components/TabButton";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useEvals } from "@/hooks/useEvals";
import { useRouterModelCatalog } from "@/hooks/useRouterModelCatalog";
import {
  createRouter,
  type ProviderKeySource,
  type RoutingStrategy,
} from "@/lib/auth";
import type { ReasoningEffort } from "@/lib/reasoning";
import {
  buildCustomConfig,
  defaultCustomFormState,
  validateCustomForm,
} from "@/lib/routerCustomRules";
import {
  buildHeuristicConfig,
  defaultHeuristicFormState,
  validateHeuristicForm,
} from "@/lib/routerHeuristics";
import { errorMessage } from "@/lib/utils";
import type { AppContext } from "@/routes/AppLayout";
import {
  defaultThinkingLevelForModels,
  providerRequiresRouterKey,
  providerSupportsManagedKey,
  providersForModels,
  resolveProviderKeySource,
} from "@/routes/routerModels";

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
  const [modelThinkingLevels, setModelThinkingLevels] = useState<
    Record<string, ReasoningEffort[]>
  >({});
  const [speculativeRouting, setSpeculativeRouting] = useState(true);
  const [providerKeys, setProviderKeys] = useState<Record<string, string>>({});
  const [providerKeySources, setProviderKeySources] = useState<
    Record<string, ProviderKeySource>
  >({});
  const [evalIds, setEvalIds] = useState<string[]>([]);
  const [strategy, setStrategy] = useState<RoutingStrategy>("slm");
  const [defaultReasoningEffort, setDefaultReasoningEffort] =
    useState<ReasoningEffort>("medium");
  const [heuristic, setHeuristic] = useState(defaultHeuristicFormState());
  const [custom, setCustom] = useState(defaultCustomFormState());
  const { evals, error: evalsError } = useEvals(ctx.currentOrg.id);
  const {
    groups: modelGroups,
    error: modelCatalogError,
  } = useRouterModelCatalog(ctx.currentOrg.id);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const models = Object.keys(modelThinkingLevels);

  const providers = useMemo(
    () => providersForModels(models, modelGroups),
    [models, modelGroups]
  );
  const resolvedProviderKeySources = useMemo(
    () =>
      Object.fromEntries(
        providers.map((provider) => [
          provider,
          resolveProviderKeySource(
            providerKeySources[provider],
            providerSupportsManagedKey(provider, modelGroups, models)
          ),
        ])
      ),
    [providers, providerKeySources, modelGroups, models]
  );
  const routerKeyProviders = providers.filter((provider) =>
    providerRequiresRouterKey(provider, modelGroups, models)
  );
  const missingUserKeyProviders = routerKeyProviders.filter(
    (provider) =>
      resolvedProviderKeySources[provider] === "user" &&
      !providerKeys[provider]?.trim()
  );

  const stepIndex = STEPS.findIndex((item) => item.key === step);
  const stepValid: Record<StepKey, boolean> = {
    name: name.trim().length > 0,
    models:
      modelGroups !== null &&
      models.length > 0 &&
      missingUserKeyProviders.length === 0,
    routing:
      models.some((model) =>
        modelThinkingLevels[model]?.includes(defaultReasoningEffort),
      ) &&
      (strategy === "slm" ||
        (strategy === "heuristic"
          ? validateHeuristicForm(heuristic, evalIds) === null
          : validateCustomForm(custom, models) === null)),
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

  function handleModelThinkingLevelsChange(
    next: Record<string, ReasoningEffort[]>,
  ) {
    setModelThinkingLevels(next);
    setDefaultReasoningEffort((current) =>
      defaultThinkingLevelForModels(next, current),
    );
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
      const customConfig =
        strategy === "custom" ? buildCustomConfig(custom, models) : null;
      const router = await createRouter(ctx.currentOrg.id, {
        name: name.trim(),
        enabled_models: models,
        provider_keys: Object.fromEntries(
          providers
            .filter(
              (provider) =>
                routerKeyProviders.includes(provider) &&
                resolvedProviderKeySources[provider] === "user"
            )
            .map((provider) => [provider, providerKeys[provider]?.trim() ?? ""])
        ),
        provider_key_sources: Object.fromEntries(
          routerKeyProviders.map((provider) => [
            provider,
            resolvedProviderKeySources[provider],
          ])
        ),
        eval_ids: evalIds,
        routing_strategy: strategy,
        heuristic_config: heuristicConfig ?? undefined,
        custom_config: customConfig ?? undefined,
        default_reasoning_effort: defaultReasoningEffort,
        model_thinking_levels: modelThinkingLevels,
        speculative_routing: speculativeRouting,
      });
      navigate(`/routers/${router.id}`);
    } catch (e) {
      setError(errorMessage(e));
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
          placeholder="Router Name"
          disabled={creating}
          autoFocus
          className="h-8 max-w-sm px-2 text-sm"
        />
      ) : null}

      {step === "models" ? (
        <RouterModelsKeysSection
          modelGroups={modelGroups}
          modelCatalogError={modelCatalogError}
          modelThinkingLevels={modelThinkingLevels}
          onModelThinkingLevelsChange={handleModelThinkingLevelsChange}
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
            speculativeRouting={speculativeRouting}
            onSpeculativeRoutingChange={setSpeculativeRouting}
            speculativeRoutingId="router-create-speculative-routing"
            evals={evals}
            evalsError={evalsError}
            evalIds={evalIds}
            onEvalIdsChange={setEvalIds}
            models={models}
            modelGroups={modelGroups}
            strategy={strategy}
            onStrategyChange={setStrategy}
            defaultReasoningEffort={defaultReasoningEffort}
            onDefaultReasoningEffortChange={setDefaultReasoningEffort}
            modelThinkingLevels={modelThinkingLevels}
            heuristic={heuristic}
            onHeuristicChange={setHeuristic}
            custom={custom}
            onCustomChange={setCustom}
            disabled={creating}
          />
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
