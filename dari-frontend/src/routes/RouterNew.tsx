import { useState, type FormEvent } from "react";
import { Link, useNavigate, useOutletContext } from "react-router-dom";
import { ArrowLeft, ArrowRight, Plus } from "lucide-react";

import {
  RouterFallbackProviderField,
  RouterModelFallbackField,
  RouterModelsKeysSection,
  RouterPersonalOAuthField,
  RouterPersonalOAuthFallbackField,
  RouterPrimaryRetriesField,
  RouterRoutingSection,
  RouterSpeculativeRoutingField,
} from "@/components/RouterFormSections";
import { TabButton } from "@/components/TabButton";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import { useEvals } from "@/hooks/useEvals";
import { useRouterModelCatalog } from "@/hooks/useRouterModelCatalog";
import { useRouterProviderCredentials } from "@/hooks/useRouterProviderCredentials";
import { createRouter, type RoutingStrategy } from "@/lib/auth";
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

const STEPS = [
  { key: "models", label: "Models & Keys" },
  { key: "routing", label: "Routing" },
  { key: "name", label: "Settings" },
] as const;

type StepKey = (typeof STEPS)[number]["key"];

export default function RouterNew() {
  const ctx = useOutletContext<AppContext>();
  const navigate = useNavigate();
  const [step, setStep] = useState<StepKey>("models");
  const [name, setName] = useState("Production Router");
  const [modelThinkingLevels, setModelThinkingLevels] = useState<
    Record<string, ReasoningEffort[]>
  >({});
  const [fastModels, setFastModels] = useState<string[]>([]);
  const [primaryRetries, setPrimaryRetries] = useState(1);
  const [modelFallbackEnabled, setModelFallbackEnabled] = useState(true);
  const [fallbackRequiresDifferentProvider, setFallbackRequiresDifferentProvider] =
    useState(true);
  const [speculativeRouting, setSpeculativeRouting] = useState(true);
  const [personalOAuthEnabled, setPersonalOAuthEnabled] = useState(true);
  const [personalOAuthFallbackEnabled, setPersonalOAuthFallbackEnabled] =
    useState(true);
  const [evalIds, setEvalIds] = useState<string[]>([]);
  const [strategy, setStrategy] = useState<RoutingStrategy>("slm");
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
  const {
    credentials,
    credentialsError,
    handleProviderCredentialChange,
    handleProviderKeyChange,
    handleProviderKeyModeChange,
    missingUserKeyProviders,
    providerCredentialIds,
    providerCredentialIdUpdates,
    providerKeys,
    providerKeyModes,
    providerKeySources,
    providerKeyUpdates,
    providers,
  } = useRouterProviderCredentials({
    organizationId: ctx.currentOrg.id,
    models,
    modelGroups,
  });

  const stepIndex = STEPS.findIndex((item) => item.key === step);
  const stepValid: Record<StepKey, boolean> = {
    name: name.trim().length > 0,
    models:
      modelGroups !== null &&
      models.length > 0 &&
      missingUserKeyProviders.length === 0,
    routing:
      strategy === "slm" ||
      (strategy === "heuristic"
        ? validateHeuristicForm(heuristic, evalIds) === null
        : validateCustomForm(custom, modelThinkingLevels) === null),
  };
  const canCreate = stepValid.name && stepValid.models && stepValid.routing;

  function handleModelThinkingLevelsChange(
    next: Record<string, ReasoningEffort[]>,
  ) {
    setModelThinkingLevels(next);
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
    if (step !== "name") {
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
        strategy === "custom"
          ? buildCustomConfig(custom, modelThinkingLevels)
          : null;
      const router = await createRouter(ctx.currentOrg.id, {
        name: name.trim(),
        enabled_models: models,
        provider_keys: providerKeyUpdates,
        provider_credential_ids: providerCredentialIdUpdates,
        provider_key_sources: providerKeySources,
        eval_ids: evalIds,
        routing_strategy: strategy,
        heuristic_config: heuristicConfig ?? undefined,
        custom_config: customConfig ?? undefined,
        model_thinking_levels: modelThinkingLevels,
        fast_models: fastModels,
        primary_retries: primaryRetries,
        model_fallback_enabled: modelFallbackEnabled,
        fallback_requires_different_provider:
          fallbackRequiresDifferentProvider,
        speculative_routing: speculativeRouting,
        personal_oauth_enabled: personalOAuthEnabled,
        personal_oauth_fallback_enabled: personalOAuthFallbackEnabled,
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
          {step === "name" ? (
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
        <div className="max-w-xl space-y-6">
          <div className="space-y-2">
            <label
              htmlFor="router-create-name"
              className="text-sm font-medium text-foreground"
            >
              Router Name
            </label>
            <Input
              id="router-create-name"
              form="router-create-form"
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="Router Name"
              disabled={creating}
              autoFocus
              className="h-8 max-w-sm px-2 text-sm"
            />
          </div>

          <Separator />
          <div className="space-y-4">
            <RouterPrimaryRetriesField
              value={primaryRetries}
              onValueChange={setPrimaryRetries}
              disabled={creating}
              id="router-create-primary-retries"
            />
            <RouterModelFallbackField
              checked={modelFallbackEnabled}
              onCheckedChange={setModelFallbackEnabled}
              disabled={creating}
              id="router-create-model-fallback"
            />
            {modelFallbackEnabled ? (
              <RouterFallbackProviderField
                requiresDifferentProvider={fallbackRequiresDifferentProvider}
                onRequiresDifferentProviderChange={
                  setFallbackRequiresDifferentProvider
                }
                disabled={creating}
                id="router-create-fallback-provider"
              />
            ) : null}
            {strategy !== "heuristic" ? (
              <RouterSpeculativeRoutingField
                checked={speculativeRouting}
                onCheckedChange={setSpeculativeRouting}
                disabled={creating}
                id="router-create-speculative-routing"
              />
            ) : null}
            {models.some((model) => model.startsWith("openai/")) ? (
              <RouterPersonalOAuthField
                checked={personalOAuthEnabled}
                onCheckedChange={setPersonalOAuthEnabled}
                disabled={creating}
                id="router-create-personal-oauth"
              />
            ) : null}
            {personalOAuthEnabled &&
            models.some((model) => model.startsWith("openai/")) ? (
              <RouterPersonalOAuthFallbackField
                checked={personalOAuthFallbackEnabled}
                onCheckedChange={setPersonalOAuthFallbackEnabled}
                disabled={creating}
                id="router-create-personal-oauth-fallback"
              />
            ) : null}
          </div>

          {error && (
            <div className="border border-destructive/50 bg-destructive/10 p-3 text-sm">
              {error}
            </div>
          )}
        </div>
      ) : null}

      {step === "models" ? (
        <RouterModelsKeysSection
          modelGroups={modelGroups}
          modelCatalogError={modelCatalogError}
          modelThinkingLevels={modelThinkingLevels}
          onModelThinkingLevelsChange={handleModelThinkingLevelsChange}
          fastModels={fastModels}
          onFastModelsChange={setFastModels}
          providers={providers}
          credentials={credentials}
          credentialsError={credentialsError}
          providerKeys={providerKeys}
          providerCredentialIds={providerCredentialIds}
          providerKeyModes={providerKeyModes}
          onProviderKeyChange={handleProviderKeyChange}
          onProviderCredentialChange={handleProviderCredentialChange}
          onProviderKeyModeChange={handleProviderKeyModeChange}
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
            primaryRetries={primaryRetries}
            onPrimaryRetriesChange={setPrimaryRetries}
            primaryRetriesId="router-create-primary-retries"
            modelFallbackEnabled={modelFallbackEnabled}
            onModelFallbackEnabledChange={setModelFallbackEnabled}
            modelFallbackId="router-create-model-fallback"
            fallbackRequiresDifferentProvider={
              fallbackRequiresDifferentProvider
            }
            onFallbackRequiresDifferentProviderChange={
              setFallbackRequiresDifferentProvider
            }
            fallbackProviderId="router-create-fallback-provider"
            speculativeRouting={speculativeRouting}
            onSpeculativeRoutingChange={setSpeculativeRouting}
            speculativeRoutingId="router-create-speculative-routing"
            personalOAuthEnabled={personalOAuthEnabled}
            onPersonalOAuthEnabledChange={setPersonalOAuthEnabled}
            personalOAuthId="router-create-personal-oauth"
            personalOAuthFallbackEnabled={personalOAuthFallbackEnabled}
            onPersonalOAuthFallbackEnabledChange={
              setPersonalOAuthFallbackEnabled
            }
            personalOAuthFallbackId="router-create-personal-oauth-fallback"
            evals={evals}
            evalsError={evalsError}
            evalIds={evalIds}
            onEvalIdsChange={setEvalIds}
            models={models}
            modelGroups={modelGroups}
            strategy={strategy}
            onStrategyChange={setStrategy}
            modelThinkingLevels={modelThinkingLevels}
            heuristic={heuristic}
            onHeuristicChange={setHeuristic}
            custom={custom}
            onCustomChange={setCustom}
            showRuntimeOptions={false}
            disabled={creating}
          />
        </div>
      ) : null}
    </div>
  );
}
