import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useOutletContext, useParams } from "react-router-dom";
import { ArrowLeft, ArrowRight, Save, Send, Undo2 } from "lucide-react";

import { RouterModelChecklist } from "@/components/RouterModelChecklist";
import {
  RouterFallbackProviderField,
  RouterModelFallbackField,
  RouterPersonalOAuthFallbackField,
  RouterEvalsSection,
  RouterPersonalOAuthField,
  RouterPrimaryRetriesField,
  RouterRoutingSection,
  RouterSpeculativeRoutingField,
} from "@/components/RouterFormSections";
import { TabButton } from "@/components/TabButton";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import {
  createAdminRouterTemplate,
  getAdminRouterModelCatalog,
  getAdminRouterTemplate,
  publishAdminRouterTemplate,
  unpublishAdminRouterTemplate,
  updateAdminRouterTemplate,
  type RouterTemplateInput,
} from "@/lib/admin";
import { listEvals, type EvalSummary, type RouterTemplate, type RoutingStrategy } from "@/lib/auth";
import type { ReasoningEffort } from "@/lib/reasoning";
import {
  buildCustomConfig,
  customFormStateFromConfig,
  defaultCustomFormState,
  validateCustomForm,
} from "@/lib/routerCustomRules";
import { errorMessage } from "@/lib/utils";
import type { AppContext } from "@/routes/AppLayout";
import { modelsSupportPersonalSubscriptions } from "@/routes/routerModels";

const STEPS = [
  { key: "models", label: "Models" },
  { key: "evals", label: "Evals" },
  { key: "routing", label: "Routing" },
  { key: "settings", label: "Settings" },
] as const;

type StepKey = (typeof STEPS)[number]["key"];
type Action = "save" | "publish" | "unpublish" | null;

export default function RouterTemplateEditor() {
  const { templatePath } = useParams<{ templatePath: string }>();
  const templateId = templatePath === "new" ? undefined : templatePath;
  const isNew = templateId === undefined;
  const ctx = useOutletContext<AppContext>();
  const navigate = useNavigate();
  const [template, setTemplate] = useState<RouterTemplate | null>(null);
  const [step, setStep] = useState<StepKey>("models");
  const [name, setName] = useState("New Router Template");
  const [description, setDescription] = useState("");
  const [modelThinkingLevels, setModelThinkingLevels] = useState<
    Record<string, ReasoningEffort[]>
  >({});
  const [modelProviders, setModelProviders] = useState<Record<string, string>>({});
  const [fastModels, setFastModels] = useState<string[]>([]);
  const [speculativeRouting, setSpeculativeRouting] = useState(true);
  const [primaryRetries, setPrimaryRetries] = useState(1);
  const [modelFallbackEnabled, setModelFallbackEnabled] = useState(true);
  const [fallbackRequiresDifferentProvider, setFallbackRequiresDifferentProvider] =
    useState(true);
  const [personalOAuthEnabled, setPersonalOAuthEnabled] = useState(true);
  const [personalOAuthFallbackEnabled, setPersonalOAuthFallbackEnabled] =
    useState(true);
  const [evalScoreImputation, setEvalScoreImputation] = useState(false);
  const [evalIds, setEvalIds] = useState<string[]>([]);
  const [strategy, setStrategy] = useState<RoutingStrategy>("slm");
  const [custom, setCustom] = useState(defaultCustomFormState());
  const [modelGroups, setModelGroups] = useState<
    Awaited<ReturnType<typeof getAdminRouterModelCatalog>> | null
  >(null);
  const [evals, setEvals] = useState<EvalSummary[] | null>(null);
  const [catalogError, setCatalogError] = useState<string | null>(null);
  const [evalsError, setEvalsError] = useState<string | null>(null);
  const [templateLoadError, setTemplateLoadError] = useState<string | null>(null);
  const [action, setAction] = useState<Action>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setModelGroups(null);
    setEvals(null);
    setCatalogError(null);
    setEvalsError(null);
    getAdminRouterModelCatalog()
      .then((groups) => {
        if (!cancelled) setModelGroups(groups);
      })
      .catch((e) => {
        if (!cancelled) setCatalogError(errorMessage(e));
      });
    listEvals(ctx.currentOrg.id)
      .then((items) => {
        if (!cancelled) {
          setEvals(items.filter((item) => item.organization_id === null));
        }
      })
      .catch((e) => {
        if (!cancelled) setEvalsError(errorMessage(e));
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentOrg.id]);

  useEffect(() => {
    if (!templateId) {
      setTemplate(null);
      setStep("models");
      setName("New Router Template");
      setDescription("");
      setModelThinkingLevels({});
      setModelProviders({});
      setFastModels([]);
      setSpeculativeRouting(true);
      setPrimaryRetries(1);
      setModelFallbackEnabled(true);
      setFallbackRequiresDifferentProvider(true);
      setPersonalOAuthEnabled(true);
      setPersonalOAuthFallbackEnabled(true);
      setEvalScoreImputation(false);
      setEvalIds([]);
      setStrategy("slm");
      setCustom(defaultCustomFormState());
      setTemplateLoadError(null);
      setAction(null);
      setActionError(null);
      return;
    }
    if (template?.id === templateId) {
      setTemplateLoadError(null);
      return;
    }
    let cancelled = false;
    setTemplate(null);
    setTemplateLoadError(null);
    getAdminRouterTemplate(templateId)
      .then((item) => {
        if (cancelled) return;
        setTemplate(item);
        setName(item.name);
        setDescription(item.description ?? "");
        setModelThinkingLevels(item.model_thinking_levels);
        setModelProviders(item.model_providers);
        setFastModels(item.fast_models);
        setSpeculativeRouting(item.speculative_routing);
        setPrimaryRetries(item.primary_retries);
        setModelFallbackEnabled(item.model_fallback_enabled);
        setFallbackRequiresDifferentProvider(
          item.fallback_requires_different_provider,
        );
        setPersonalOAuthEnabled(item.personal_oauth_enabled);
        setPersonalOAuthFallbackEnabled(
          item.personal_oauth_fallback_enabled,
        );
        setEvalScoreImputation(item.eval_score_imputation);
        setEvalIds(item.eval_ids);
        setStrategy(item.routing_strategy);
        setCustom(customFormStateFromConfig(item.custom_config));
      })
      .catch((e) => {
        if (!cancelled) setTemplateLoadError(errorMessage(e));
      });
    return () => {
      cancelled = true;
    };
  }, [template?.id, templateId]);

  const models = Object.keys(modelThinkingLevels);
  const stepIndex = STEPS.findIndex((item) => item.key === step);
  const stepValid: Record<StepKey, boolean> = {
    models: modelGroups !== null && models.length > 0,
    evals: true,
    routing:
      strategy === "slm" ||
      validateCustomForm(custom, modelThinkingLevels) === null,
    settings: name.trim().length > 0,
  };
  const canSave = Object.values(stepValid).every(Boolean);

  function goBack() {
    if (stepIndex > 0) setStep(STEPS[stepIndex - 1].key);
  }

  function goNext() {
    if (stepIndex < STEPS.length - 1 && stepValid[step]) {
      setStep(STEPS[stepIndex + 1].key);
    }
  }

  function buildInput(): RouterTemplateInput {
    const customConfig =
      strategy === "custom"
        ? buildCustomConfig(custom, modelThinkingLevels)
        : null;
    return {
      name: name.trim(),
      description: description.trim() || null,
      enabled_models: models,
      model_providers: modelProviders,
      eval_ids: evalIds,
      routing_strategy: strategy,
      ...(customConfig ? { custom_config: customConfig } : {}),
      model_thinking_levels: modelThinkingLevels,
      fast_models: fastModels,
      speculative_routing: speculativeRouting,
      primary_retries: primaryRetries,
      model_fallback_enabled: modelFallbackEnabled,
      fallback_requires_different_provider: fallbackRequiresDifferentProvider,
      personal_oauth_enabled: personalOAuthEnabled,
      personal_oauth_fallback_enabled: personalOAuthFallbackEnabled,
      eval_score_imputation: evalScoreImputation,
    };
  }

  async function saveTemplate(): Promise<RouterTemplate> {
    const saved = templateId
      ? await updateAdminRouterTemplate(templateId, buildInput())
      : await createAdminRouterTemplate(buildInput());
    setTemplate(saved);
    if (!templateId) {
      navigate(`/admin/router-templates/${saved.id}`, { replace: true });
    }
    return saved;
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (step !== "settings") {
      goNext();
      return;
    }
    if (!canSave) return;
    setAction("save");
    setActionError(null);
    try {
      await saveTemplate();
    } catch (e) {
      setActionError(errorMessage(e));
    } finally {
      setAction(null);
    }
  }

  async function handlePublish() {
    if (!templateId || !canSave) return;
    setAction("publish");
    setActionError(null);
    try {
      await saveTemplate();
      setTemplate(await publishAdminRouterTemplate(templateId));
    } catch (e) {
      setActionError(errorMessage(e));
    } finally {
      setAction(null);
    }
  }

  async function handleUnpublish() {
    if (!templateId) return;
    setAction("unpublish");
    setActionError(null);
    try {
      setTemplate(await unpublishAdminRouterTemplate(templateId));
    } catch (e) {
      setActionError(errorMessage(e));
    } finally {
      setAction(null);
    }
  }

  if (!isNew && template === null) {
    return (
      <div className="px-6 py-6">
        <Link
          to="/admin/router-templates"
          className="mb-4 inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"
        >
          <ArrowLeft className="h-4 w-4" />
          Router Templates
        </Link>
        {templateLoadError ? (
          <div className="border border-destructive/50 bg-destructive/10 p-3 text-sm">
            Could Not Load Router Template: {templateLoadError}
          </div>
        ) : (
          <p className="text-sm text-muted-foreground" aria-live="polite">
            Loading Router Template…
          </p>
        )}
      </div>
    );
  }

  return (
    <div className="px-6 py-6">
      <Link
        to="/admin/router-templates"
        className="mb-4 inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="h-4 w-4" />
        Router Templates
      </Link>

      <form id="router-template-form" onSubmit={handleSubmit} className="contents" />

      <div className="sticky top-0 z-20 -mx-6 mb-4 flex flex-col gap-4 border-b border-border bg-background/95 px-6 py-3 backdrop-blur supports-[backdrop-filter]:bg-background/80 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <h1 className="truncate text-xl font-medium">
              {isNew ? "Create Router Template" : name}
            </h1>
            {!isNew ? (
              <span
                className={`shrink-0 border px-2 py-0.5 text-[11px] ${
                  template?.published_at
                    ? "border-brand/40 bg-brand/10 text-brand"
                    : "border-border bg-muted/20 text-muted-foreground"
                }`}
              >
                {template?.published_at ? "Published" : "Draft"}
              </span>
            ) : null}
          </div>
          <p className="mt-1 text-sm text-muted-foreground">
            Step {stepIndex + 1} of {STEPS.length}: {STEPS[stepIndex].label}
          </p>
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          {stepIndex > 0 ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={goBack}
              disabled={action !== null}
            >
              Back
            </Button>
          ) : null}
          {step === "settings" ? (
            <Button
              type="submit"
              form="router-template-form"
              size="sm"
              disabled={action !== null || !canSave}
            >
              <Save className="mr-1 h-4 w-4" />
              {action === "save" ? "Saving…" : isNew ? "Save Draft" : "Save Changes"}
            </Button>
          ) : (
            <Button
              type="submit"
              form="router-template-form"
              size="sm"
              disabled={action !== null || !stepValid[step]}
            >
              Next
              <ArrowRight className="ml-1 h-4 w-4" />
            </Button>
          )}
          {!isNew ? (
            template?.published_at ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={handleUnpublish}
                disabled={action !== null}
              >
                <Undo2 className="mr-1 h-4 w-4" />
                {action === "unpublish" ? "Unpublishing…" : "Unpublish"}
              </Button>
            ) : (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={handlePublish}
                disabled={action !== null || !canSave}
              >
                <Send className="mr-1 h-4 w-4" />
                {action === "publish" ? "Publishing…" : "Publish"}
              </Button>
            )
          ) : null}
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

      {catalogError ? (
        <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm">
          Could Not Load Router Configuration Options: {catalogError}
        </div>
      ) : null}
      {actionError ? (
        <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {actionError}
        </div>
      ) : null}

      {step === "models" ? (
        modelGroups === null && catalogError === null ? (
          <p className="text-sm text-muted-foreground">Loading Models…</p>
        ) : modelGroups !== null ? (
          <div>
            <RouterModelChecklist
              groups={modelGroups}
              value={modelThinkingLevels}
              onChange={setModelThinkingLevels}
              modelProviders={modelProviders}
              onModelProvidersChange={setModelProviders}
              fastModels={fastModels}
              onFastModelsChange={setFastModels}
              disabled={action !== null}
            />
            <div className="mt-6 border border-border bg-muted/20 p-3 text-xs text-muted-foreground">
              Provider credentials are never stored in a template. Managed keys
              are selected when supported; organizations provide their own key
              before creating a copy otherwise.
            </div>
          </div>
        ) : null
      ) : null}

      {step === "evals" ? (
        <RouterEvalsSection
          organizationId={ctx.currentOrg.id}
          evals={evals}
          evalsError={evalsError}
          evalIds={evalIds}
          onEvalIdsChange={setEvalIds}
          evalScoreImputation={evalScoreImputation}
          onEvalScoreImputationChange={setEvalScoreImputation}
          modelThinkingLevels={modelThinkingLevels}
          disabled={action !== null}
        />
      ) : null}

      {step === "routing" ? (
        <RouterRoutingSection
          primaryRetries={primaryRetries}
          onPrimaryRetriesChange={setPrimaryRetries}
          modelFallbackEnabled={modelFallbackEnabled}
          onModelFallbackEnabledChange={setModelFallbackEnabled}
          fallbackRequiresDifferentProvider={fallbackRequiresDifferentProvider}
          onFallbackRequiresDifferentProviderChange={
            setFallbackRequiresDifferentProvider
          }
          speculativeRouting={speculativeRouting}
          onSpeculativeRoutingChange={setSpeculativeRouting}
          personalOAuthEnabled={personalOAuthEnabled}
          onPersonalOAuthEnabledChange={setPersonalOAuthEnabled}
          personalOAuthFallbackEnabled={personalOAuthFallbackEnabled}
          onPersonalOAuthFallbackEnabledChange={
            setPersonalOAuthFallbackEnabled
          }
          models={models}
          modelGroups={modelGroups}
          strategy={strategy}
          onStrategyChange={setStrategy}
          modelThinkingLevels={modelThinkingLevels}
          custom={custom}
          onCustomChange={setCustom}
          showRuntimeOptions={false}
          disabled={action !== null}
        />
      ) : null}

      {step === "settings" ? (
        <div className="max-w-xl space-y-6">
          <div className="space-y-2">
            <label htmlFor="router-template-name" className="text-sm font-medium">
              Template Name
            </label>
            <Input
              id="router-template-name"
              form="router-template-form"
              value={name}
              onChange={(event) => setName(event.target.value)}
              disabled={action !== null}
              maxLength={120}
            />
          </div>
          <div className="space-y-2">
            <label
              htmlFor="router-template-description"
              className="text-sm font-medium"
            >
              Description
            </label>
            <textarea
              id="router-template-description"
              form="router-template-form"
              value={description}
              onChange={(event) => setDescription(event.target.value)}
              disabled={action !== null}
              maxLength={500}
              rows={3}
              placeholder="What this router is optimized for."
              className="min-h-20 w-full resize-y border border-input bg-background px-3 py-2 text-sm outline-none ring-offset-background placeholder:text-muted-foreground focus-visible:ring-1 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50"
            />
          </div>
          <Separator />
          <div className="space-y-4">
            <RouterPrimaryRetriesField
              value={primaryRetries}
              onValueChange={setPrimaryRetries}
              disabled={action !== null}
              id="router-template-primary-retries"
            />
            <RouterModelFallbackField
              checked={modelFallbackEnabled}
              onCheckedChange={setModelFallbackEnabled}
              disabled={action !== null}
              id="router-template-model-fallback"
            />
            {modelFallbackEnabled ? (
              <RouterFallbackProviderField
                requiresDifferentProvider={fallbackRequiresDifferentProvider}
                onRequiresDifferentProviderChange={
                  setFallbackRequiresDifferentProvider
                }
                disabled={action !== null}
                id="router-template-fallback-provider"
              />
            ) : null}
            <RouterSpeculativeRoutingField
              checked={speculativeRouting}
              onCheckedChange={setSpeculativeRouting}
              disabled={action !== null}
              id="router-template-speculative-routing"
            />
            {modelsSupportPersonalSubscriptions(models) ? (
              <RouterPersonalOAuthField
                checked={personalOAuthEnabled}
                onCheckedChange={setPersonalOAuthEnabled}
                disabled={action !== null}
                id="router-template-personal-oauth"
              />
            ) : null}
            {personalOAuthEnabled &&
            modelsSupportPersonalSubscriptions(models) ? (
              <RouterPersonalOAuthFallbackField
                checked={personalOAuthFallbackEnabled}
                onCheckedChange={setPersonalOAuthFallbackEnabled}
                disabled={action !== null}
                id="router-template-personal-oauth-fallback"
              />
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  );
}
