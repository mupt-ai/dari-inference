import { useEffect, useState, type FormEvent } from "react";
import {
  Link,
  useNavigate,
  useOutletContext,
  useSearchParams,
} from "react-router-dom";
import { ArrowLeft, ArrowRight, ChevronDown, Plus } from "lucide-react";

import {
  RouterFallbackProviderField,
  RouterImageCapabilityFilteringField,
  RouterModelFallbackField,
  RouterModelSuggestionPicker,
  RouterModelsKeysSection,
  RouterEvalsSection,
  RouterWorkloadPresetPicker,
  RouterPersonalOAuthField,
  RouterPersonalOAuthFallbackField,
  RouterPrimaryRetriesField,
  RouterRoutingSection,
  RouterSpeculativeRoutingField,
} from "@/components/RouterFormSections";
import { RouterOutputTokenOverridesField } from "@/components/RouterOutputTokenOverrides";
import { TabButton } from "@/components/TabButton";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import { useEvals } from "@/hooks/useEvals";
import { useRouterModelCatalog } from "@/hooks/useRouterModelCatalog";
import { useRouterModelSuggestions } from "@/hooks/useRouterModelSuggestions";
import { useRouterProviderCredentials } from "@/hooks/useRouterProviderCredentials";
import {
  createRouter,
  listPublishedRouterTemplates,
  type RouterTemplate,
  type RoutingStrategy,
} from "@/lib/auth";
import type { ReasoningEffort } from "@/lib/reasoning";
import {
  buildCustomConfig,
  customFormStateFromConfig,
  defaultCustomFormState,
  validateCustomForm,
} from "@/lib/routerCustomRules";
import {
  evalIdsForWorkloadPreset,
  evalNamesForIds,
  type RouterWorkloadPresetId,
} from "@/lib/routerEvalPresets";
import {
  applyModelSuggestion,
  type RouterModelSuggestionId,
} from "@/lib/routerModelSuggestions";
import {
  prunedOutputTokenOverrides,
  type OutputTokenOverrides,
} from "@/lib/routerOutputTokenOverrides";
import { errorMessage } from "@/lib/utils";
import type { AppContext } from "@/routes/AppLayout";
import { modelsSupportPersonalSubscriptions } from "@/routes/routerModels";

const STEPS = [
  { key: "models", label: "Models & Keys" },
  { key: "evals", label: "Workload" },
  { key: "routing", label: "Routing" },
  { key: "name", label: "Finish" },
] as const;

type StepKey = (typeof STEPS)[number]["key"];

export default function RouterNew() {
  const ctx = useOutletContext<AppContext>();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const templateId = searchParams.get("template");
  const [template, setTemplate] = useState<RouterTemplate | null>(null);
  const [templateError, setTemplateError] = useState<string | null>(null);
  const [step, setStep] = useState<StepKey>("models");
  const [name, setName] = useState("Production Router");
  const [modelThinkingLevels, setModelThinkingLevels] = useState<
    Record<string, ReasoningEffort[]>
  >({});
  const [fastModels, setFastModels] = useState<string[]>([]);
  const [modelProviders, setModelProviders] = useState<Record<string, string>>({});
  const [primaryRetries, setPrimaryRetries] = useState(1);
  const [modelFallbackEnabled, setModelFallbackEnabled] = useState(true);
  const [fallbackRequiresDifferentProvider, setFallbackRequiresDifferentProvider] =
    useState(true);
  const [speculativeRouting, setSpeculativeRouting] = useState(true);
  const [personalOAuthEnabled, setPersonalOAuthEnabled] = useState(true);
  const [personalOAuthFallbackEnabled, setPersonalOAuthFallbackEnabled] =
    useState(true);
  const [evalScoreImputation, setEvalScoreImputation] = useState(false);
  const [imageCapabilityFiltering, setImageCapabilityFiltering] =
    useState(true);
  const [evalIds, setEvalIds] = useState<string[]>([]);
  const [workloadPreset, setWorkloadPreset] =
    useState<RouterWorkloadPresetId | null>("coding");
  const [modelSuggestion, setModelSuggestion] =
    useState<RouterModelSuggestionId | null>("general");
  const [strategy, setStrategy] = useState<RoutingStrategy>("slm");
  const [custom, setCustom] = useState(defaultCustomFormState());
  const [outputTokenOverrides, setOutputTokenOverrides] =
    useState<OutputTokenOverrides>({});
  const { evals, error: evalsError } = useEvals(ctx.currentOrg.id);
  const {
    groups: modelGroups,
    error: modelCatalogError,
  } = useRouterModelCatalog(ctx.currentOrg.id);
  const { suggestions: modelSuggestions, error: modelSuggestionsError } =
    useRouterModelSuggestions(ctx.currentOrg.id);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const templateLoading = Boolean(
    templateId && template === null && templateError === null,
  );
  const formDisabled = creating || templateLoading;
  const models = Object.keys(modelThinkingLevels);
  const {
    credentials,
    credentialsError,
    handleProviderCredentialChange,
    handleProviderKeyModeChange,
    missingUserKeyProviders,
    providerCredentialIds,
    providerCredentialIdUpdates,
    providerKeyModes,
    providerKeySources,
  } = useRouterProviderCredentials({
    organizationId: ctx.currentOrg.id,
    models,
    modelGroups,
    modelProviders,
  });

  useEffect(() => {
    function resetForm() {
      setStep("models");
      setName("Production Router");
      setModelThinkingLevels({});
      setFastModels([]);
      setModelProviders({});
      setPrimaryRetries(1);
      setModelFallbackEnabled(true);
      setFallbackRequiresDifferentProvider(true);
      setSpeculativeRouting(true);
      setPersonalOAuthEnabled(true);
      setPersonalOAuthFallbackEnabled(true);
      setEvalScoreImputation(true);
      setImageCapabilityFiltering(true);
      setEvalIds([]);
      setWorkloadPreset("coding");
      setModelSuggestion("general");
      setStrategy("slm");
      setCustom(defaultCustomFormState());
      setOutputTokenOverrides({});
    }

    if (!templateId) {
      setTemplate(null);
      setTemplateError(null);
      resetForm();
      return;
    }
    let cancelled = false;
    setTemplate(null);
    setTemplateError(null);
    resetForm();
    listPublishedRouterTemplates(ctx.currentOrg.id)
      .then((items) => {
        if (cancelled) return;
        const found = items.find((item) => item.id === templateId);
        if (!found) {
          setTemplateError("This router template is unavailable or unpublished.");
          return;
        }
        setTemplate(found);
        setName(found.name);
        setModelThinkingLevels(found.model_thinking_levels);
        setFastModels(found.fast_models);
        setModelProviders(found.model_providers);
        setSpeculativeRouting(found.speculative_routing);
        setPrimaryRetries(found.primary_retries);
        setModelFallbackEnabled(found.model_fallback_enabled);
        setFallbackRequiresDifferentProvider(
          found.fallback_requires_different_provider,
        );
        setEvalScoreImputation(found.eval_score_imputation);
        setPersonalOAuthEnabled(found.personal_oauth_enabled);
        setPersonalOAuthFallbackEnabled(
          found.personal_oauth_fallback_enabled,
        );
        setEvalIds(found.eval_ids);
        setWorkloadPreset(null);
        setModelSuggestion(null);
        setStrategy(found.routing_strategy);
        setCustom(customFormStateFromConfig(found.custom_config));
      })
      .catch((e) => {
        if (!cancelled) setTemplateError(errorMessage(e));
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentOrg.id, templateId]);

  useEffect(() => {
    if (!templateId && evals !== null && workloadPreset !== null) {
      setEvalIds(evalIdsForWorkloadPreset(workloadPreset, evals));
    }
  }, [evals, templateId, workloadPreset]);

  useEffect(() => {
    if (
      templateId ||
      modelGroups === null ||
      modelSuggestions === null ||
      modelSuggestion === null
    )
      return;
    const suggestion = modelSuggestions.find(
      (item) => item.id === modelSuggestion,
    );
    if (!suggestion) return;
    const result = applyModelSuggestion(suggestion, modelGroups);
    setModelProviders(result.modelProviders);
    setModelThinkingLevels(result.modelThinkingLevels);
    setFastModels(result.fastModels);
  }, [modelGroups, modelSuggestions, modelSuggestion, templateId]);

  function handleModelSuggestionSelect(next: RouterModelSuggestionId) {
    setModelSuggestion(next);
    if (modelGroups === null || modelSuggestions === null) return;
    const suggestion = modelSuggestions.find((item) => item.id === next);
    if (!suggestion) return;
    const result = applyModelSuggestion(suggestion, modelGroups);
    setModelProviders(result.modelProviders);
    setModelThinkingLevels(result.modelThinkingLevels);
    setFastModels(result.fastModels);
  }

  function handleManualModelEdit(next: Record<string, ReasoningEffort[]>) {
    setModelSuggestion(null);
    setModelThinkingLevels(next);
  }

  const selectedEvalNames =
    evals === null ? [] : evalNamesForIds(evalIds, evals);
  const benchmarkPreview =
    selectedEvalNames.length === 0
      ? "No benchmarks selected"
      : `${selectedEvalNames.slice(0, 2).join(", ")}${
          selectedEvalNames.length > 2
            ? ` +${selectedEvalNames.length - 2} more`
            : ""
        }`;

  const stepIndex = STEPS.findIndex((item) => item.key === step);
  const stepValid: Record<StepKey, boolean> = {
    name: name.trim().length > 0,
    models:
      modelGroups !== null &&
      models.length > 0 &&
      missingUserKeyProviders.length === 0,
    evals: true,
    routing:
      strategy === "slm" ||
      validateCustomForm(custom, modelThinkingLevels) === null,
  };
  const canCreate =
    (!templateId || template !== null) &&
    stepValid.name &&
    stepValid.models &&
    stepValid.evals &&
    stepValid.routing;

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
      const customConfig =
        strategy === "custom"
          ? buildCustomConfig(custom, modelThinkingLevels)
          : null;
      const router = await createRouter(ctx.currentOrg.id, {
        name: name.trim(),
        enabled_models: models,
        model_providers: modelProviders,
        provider_credential_ids: providerCredentialIdUpdates,
        provider_key_sources: providerKeySources,
        eval_ids: evalIds,
        routing_strategy: strategy,
        custom_config: customConfig ?? undefined,
        model_thinking_levels: modelThinkingLevels,
        model_output_token_overrides: prunedOutputTokenOverrides(
          outputTokenOverrides,
          models,
          modelThinkingLevels,
        ),
        fast_models: fastModels,
        primary_retries: primaryRetries,
        model_fallback_enabled: modelFallbackEnabled,
        fallback_requires_different_provider:
          fallbackRequiresDifferentProvider,
        speculative_routing: speculativeRouting,
        personal_oauth_enabled: personalOAuthEnabled,
        personal_oauth_fallback_enabled: personalOAuthFallbackEnabled,
        eval_score_imputation: evalScoreImputation,
        image_capability_filtering: imageCapabilityFiltering,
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
          <h1 className="text-xl font-medium">
            {template ? `Create From ${template.name}` : "Create Router"}
          </h1>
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
              disabled={formDisabled}
            >
              Back
            </Button>
          ) : null}
          {step === "name" ? (
            <Button
              type="submit"
              form="router-create-form"
              size="sm"
              disabled={formDisabled || !canCreate}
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
              disabled={formDisabled || !stepValid[step]}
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
            disabled={formDisabled || index > stepIndex}
            onClick={() => {
              if (index < stepIndex) setStep(item.key);
            }}
          >
            {index + 1}. {item.label}
          </TabButton>
        ))}
      </div>

      {templateId && template === null && !templateError ? (
        <div className="mb-6 border border-border bg-muted/20 p-3 text-sm text-muted-foreground">
          Loading Router Template…
        </div>
      ) : null}
      {templateError ? (
        <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm">
          <p>{templateError}</p>
          <Button
            asChild
            type="button"
            variant="outline"
            size="sm"
            className="mt-3"
          >
            <Link to="/routers/new">Continue Without Template</Link>
          </Button>
        </div>
      ) : null}
      {template ? (
        <div className="mb-6 border border-brand/40 bg-brand/10 p-3 text-sm">
          <span className="font-medium">Template Copy</span>
          <p className="mt-1 text-xs text-muted-foreground">
            {template.description ??
              "Review this configuration and add any required provider credentials."}
            {" "}Your router will be independent after creation.
          </p>
        </div>
      ) : null}

      {step === "name" ? (
        <div className="space-y-6">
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
                disabled={formDisabled}
                autoFocus
                className="h-8 max-w-sm px-2 text-sm"
              />
            </div>

            {modelsSupportPersonalSubscriptions(models) ? (
              <>
                <Separator />
                <div className="space-y-4">
                  <RouterPersonalOAuthField
                    checked={personalOAuthEnabled}
                    onCheckedChange={setPersonalOAuthEnabled}
                    disabled={formDisabled}
                    id="router-create-personal-oauth"
                  />
                  {personalOAuthEnabled ? (
                    <RouterPersonalOAuthFallbackField
                      checked={personalOAuthFallbackEnabled}
                      onCheckedChange={setPersonalOAuthFallbackEnabled}
                      disabled={formDisabled}
                      id="router-create-personal-oauth-fallback"
                    />
                  ) : null}
                </div>
              </>
            ) : null}
          </div>

          <details className="group max-w-3xl border border-border bg-card">
            <summary className="flex cursor-pointer list-none items-center justify-between px-4 py-3 text-sm font-medium hover:bg-accent [&::-webkit-details-marker]:hidden">
              Advanced Settings
              <ChevronDown className="h-4 w-4 text-muted-foreground transition-transform group-open:rotate-180" />
            </summary>
            <div className="space-y-4 border-t border-border p-4">
              <p className="text-xs text-muted-foreground">
                These defaults work for most routers. Change them only when you
                need different failure handling or model-specific limits.
              </p>
              <RouterPrimaryRetriesField
                value={primaryRetries}
                onValueChange={setPrimaryRetries}
                disabled={formDisabled}
                id="router-create-primary-retries"
              />
              <RouterModelFallbackField
                checked={modelFallbackEnabled}
                onCheckedChange={setModelFallbackEnabled}
                disabled={formDisabled}
                id="router-create-model-fallback"
              />
              {modelFallbackEnabled ? (
                <RouterFallbackProviderField
                  requiresDifferentProvider={fallbackRequiresDifferentProvider}
                  onRequiresDifferentProviderChange={
                    setFallbackRequiresDifferentProvider
                  }
                  disabled={formDisabled}
                  id="router-create-fallback-provider"
                />
              ) : null}
              <RouterSpeculativeRoutingField
                checked={speculativeRouting}
                onCheckedChange={setSpeculativeRouting}
                disabled={formDisabled}
                id="router-create-speculative-routing"
              />
              <RouterImageCapabilityFilteringField
                checked={imageCapabilityFiltering}
                onCheckedChange={setImageCapabilityFiltering}
                disabled={formDisabled}
                id="router-create-image-capability-filtering"
              />
              <Separator />
              <RouterOutputTokenOverridesField
                models={models}
                modelGroups={modelGroups}
                modelThinkingLevels={modelThinkingLevels}
                value={outputTokenOverrides}
                onChange={setOutputTokenOverrides}
                disabled={formDisabled}
              />
            </div>
          </details>

          {error && (
            <div className="border border-destructive/50 bg-destructive/10 p-3 text-sm">
              {error}
            </div>
          )}
        </div>
      ) : null}

      {step === "models" ? (
        <div className="space-y-6">
          {modelSuggestionsError ? (
            <div className="border border-destructive/50 bg-destructive/10 p-3 text-sm">
              {modelSuggestionsError}
            </div>
          ) : null}
          <RouterModelSuggestionPicker
            suggestions={modelSuggestions ?? []}
            value={modelSuggestion}
            onSelect={handleModelSuggestionSelect}
            onCustom={() => {
              setModelSuggestion(null);
            }}
            disabled={formDisabled || modelGroups === null || modelSuggestions === null}
          />
          <RouterModelsKeysSection
            modelGroups={modelGroups}
            modelCatalogError={modelCatalogError}
            modelThinkingLevels={modelThinkingLevels}
            onModelThinkingLevelsChange={handleManualModelEdit}
            fastModels={fastModels}
            onFastModelsChange={(next) => {
              setModelSuggestion(null);
              setFastModels(next);
            }}
            modelProviders={modelProviders}
            onModelProvidersChange={(next) => {
              setModelSuggestion(null);
              setModelProviders(next);
            }}
            credentials={credentials}
            credentialsError={credentialsError}
            providerCredentialIds={providerCredentialIds}
            providerKeyModes={providerKeyModes}
            onProviderCredentialChange={handleProviderCredentialChange}
            onProviderKeyModeChange={handleProviderKeyModeChange}
            missingUserKeyProviders={missingUserKeyProviders}
            missingKeysAction="continue"
            disabled={formDisabled}
          />
        </div>
      ) : null}

      {step === "evals" ? (
        <div className="space-y-6">
          <RouterWorkloadPresetPicker
            value={workloadPreset}
            onChange={(next) => {
              setWorkloadPreset(next);
              if (evals !== null) {
                setEvalIds(evalIdsForWorkloadPreset(next, evals));
              }
            }}
            onCustom={() => {
              setWorkloadPreset(null);
            }}
            disabled={formDisabled || evals === null}
          />
          <details
            open={workloadPreset === null}
            className="group border border-border bg-card"
          >
            <summary className="cursor-pointer list-none px-4 py-3 hover:bg-accent [&::-webkit-details-marker]:hidden">
              <span className="flex items-center justify-between gap-4">
                <span className="min-w-0">
                  <span className="block text-sm font-medium">
                    Benchmark Evidence
                  </span>
                  <span className="mt-1 block truncate text-xs font-normal text-muted-foreground">
                    {evals === null ? "Loading benchmarks…" : benchmarkPreview}
                  </span>
                </span>
                <span className="flex shrink-0 items-center gap-2 text-xs font-normal text-muted-foreground">
                  {evalIds.length} Selected
                  <ChevronDown className="h-3.5 w-3.5 transition-transform group-open:rotate-180" />
                </span>
              </span>
            </summary>
            <div className="border-t border-border p-4">
              <RouterEvalsSection
                organizationId={ctx.currentOrg.id}
                evals={evals}
                evalsError={evalsError}
                evalIds={evalIds}
                onEvalIdsChange={(next) => {
                  setEvalIds(next);
                  setWorkloadPreset(null);
                }}
                evalScoreImputation={evalScoreImputation}
                onEvalScoreImputationChange={setEvalScoreImputation}
                modelThinkingLevels={modelThinkingLevels}
                disabled={formDisabled}
              />
            </div>
          </details>
        </div>
      ) : null}

      {step === "routing" ? (
        <div>
          <RouterRoutingSection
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
            models={models}
            modelGroups={modelGroups}
            strategy={strategy}
            onStrategyChange={setStrategy}
            modelThinkingLevels={modelThinkingLevels}
            custom={custom}
            onCustomChange={setCustom}
            showRuntimeOptions={false}
            disabled={formDisabled}
          />
        </div>
      ) : null}
    </div>
  );
}
