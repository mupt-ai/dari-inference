import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate, useOutletContext, useParams } from "react-router-dom";
import {
  ArrowLeft,
  Check,
  Copy,
  Trash2,
} from "lucide-react";

import {
  RouterAdvancedSettings,
  RouterModelsKeysSection,
  RouterPersonalOAuthField,
  RouterPersonalOAuthFallbackField,
  RouterRoutingSection,
  RouterEvalsSection,
} from "@/components/RouterFormSections";
import { TabButton } from "@/components/TabButton";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import { useEvals } from "@/hooks/useEvals";
import { useRouterModelCatalog } from "@/hooks/useRouterModelCatalog";
import { useRouterProviderCredentials } from "@/hooks/useRouterProviderCredentials";
import {
  deleteRouter,
  getRouter,
  listRouterRequests,
  setDefaultRouter,
  updateRouter,
  type Router as ModelRouter,
  type RouterRequest,
  type RoutingStrategy,
  type SubscriptionFallbackModel,
} from "@/lib/auth";
import type { ReasoningEffort } from "@/lib/reasoning";
import {
  buildCustomConfig,
  customConfigsEqual,
  customFormStateFromConfig,
  validateCustomForm,
} from "@/lib/routerCustomRules";
import { ROUTING_URL } from "@/lib/env";
import { routerChatCompletionsEndpoint } from "@/lib/routingEndpoints";
import { formatDateTime, formatDuration } from "@/lib/format";
import {
  outputTokenOverridesEqual,
  prunedOutputTokenOverrides,
  type OutputTokenOverrides,
} from "@/lib/routerOutputTokenOverrides";
import { cn, copyTextToClipboard, errorMessage } from "@/lib/utils";
import type { AppContext } from "@/routes/AppLayout";
import { modelsSupportPersonalSubscriptions } from "@/routes/routerModels";

const TABS = [
  { key: "general", label: "General" },
  { key: "models", label: "Models & Keys" },
  { key: "evals", label: "Evals" },
  { key: "routing", label: "Routing" },
  { key: "requests", label: "Requests" },
] as const;

type TabKey = (typeof TABS)[number]["key"];

const REQUESTS_PAGE_SIZE = 20;

export default function RouterDetail() {
  const { routerId } = useParams();
  const ctx = useOutletContext<AppContext>();
  const navigate = useNavigate();
  const [tab, setTab] = useState<TabKey>("general");
  const [router, setRouter] = useState<ModelRouter | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [name, setName] = useState("");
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
  const [allowLongContext, setAllowLongContext] = useState(false);
  const [personalOAuthEnabled, setPersonalOAuthEnabled] = useState(true);
  const [personalOAuthFallbackEnabled, setPersonalOAuthFallbackEnabled] =
    useState(true);
  const [subscriptionFallbackModels, setSubscriptionFallbackModels] =
    useState<Record<string, SubscriptionFallbackModel>>({});
  const [evalScoreImputation, setEvalScoreImputation] = useState(false);
  const [imageCapabilityFiltering, setImageCapabilityFiltering] =
    useState(true);
  const [evalIds, setEvalIds] = useState<string[]>([]);
  const [strategy, setStrategy] = useState<RoutingStrategy>("dari");
  const [custom, setCustom] = useState(customFormStateFromConfig(null));
  const [outputTokenOverrides, setOutputTokenOverrides] =
    useState<OutputTokenOverrides>({});
  const { evals, error: evalsError } = useEvals(ctx.currentOrg.id);
  const {
    groups: modelGroups,
    error: modelCatalogError,
  } = useRouterModelCatalog(ctx.currentOrg.id);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [copiedValue, setCopiedValue] = useState<"curl" | "endpoint" | null>(null);
  const [copyError, setCopyError] = useState<string | null>(null);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [settingDefault, setSettingDefault] = useState(false);
  const [defaultError, setDefaultError] = useState<string | null>(null);
  const [requests, setRequests] = useState<RouterRequest[]>([]);
  const [requestsLoading, setRequestsLoading] = useState(false);
  const [requestsLoadingMore, setRequestsLoadingMore] = useState(false);
  const [requestsError, setRequestsError] = useState<string | null>(null);
  const [requestsNextOffset, setRequestsNextOffset] = useState<number | null>(null);
  // Bumped whenever the request list reloads so in-flight load-more results
  // from a previous org/router/tab are discarded instead of appended.
  const requestsGeneration = useRef(0);

  useEffect(() => {
    if (!routerId) return;
    let cancelled = false;
    getRouter(ctx.currentOrg.id, routerId)
      .then((item) => {
        if (cancelled) return;
        setRouter(item);
        setName(item.name);
        setModelThinkingLevels(item.model_thinking_levels);
        setFastModels(item.fast_models);
        setModelProviders(item.model_providers);
        setPrimaryRetries(item.primary_retries);
        setModelFallbackEnabled(item.model_fallback_enabled);
        setFallbackRequiresDifferentProvider(
          item.fallback_requires_different_provider
        );
        setSpeculativeRouting(item.speculative_routing);
        setPersonalOAuthEnabled(item.personal_oauth_enabled);
        setPersonalOAuthFallbackEnabled(
          item.personal_oauth_fallback_enabled
        );
        setSubscriptionFallbackModels(item.subscription_fallback_models ?? {});
        setEvalScoreImputation(item.eval_score_imputation);
        setImageCapabilityFiltering(item.image_capability_filtering);
        setAllowLongContext(item.allow_long_context ?? false);
        setEvalIds(item.evals.map((evalCard) => evalCard.id));
        setStrategy(item.routing_strategy);
        setCustom(customFormStateFromConfig(item.custom_config));
        setOutputTokenOverrides(item.model_output_token_overrides ?? {});
      })
      .catch((e) => {
        if (!cancelled) setError(errorMessage(e));
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentOrg.id, routerId]);

  const requestsRouterId = router?.id ?? null;
  useEffect(() => {
    if (tab !== "requests" || requestsRouterId === null) return;
    let cancelled = false;
    requestsGeneration.current += 1;
    setRequests([]);
    setRequestsNextOffset(null);
    setRequestsLoading(true);
    setRequestsError(null);
    listRouterRequests(ctx.currentOrg.id, requestsRouterId, {
      limit: REQUESTS_PAGE_SIZE,
    })
      .then((page) => {
        if (cancelled) return;
        setRequests(page.requests);
        setRequestsNextOffset(page.next_offset);
      })
      .catch((e) => {
        if (!cancelled) setRequestsError(e instanceof Error ? e.message : String(e));
      })
      .finally(() => {
        if (!cancelled) setRequestsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentOrg.id, requestsRouterId, tab]);

  const models = Object.keys(modelThinkingLevels);
  const {
    credentials,
    credentialsError,
    handleProviderCredentialChange,
    handleProviderKeyModeChange,
    hasChanges: providerCredentialsHaveChanges,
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
    subscriptionFallbackModels:
      !personalOAuthEnabled || personalOAuthFallbackEnabled
        ? {}
        : subscriptionFallbackModels,
    router,
  });
  const missingUserProviderKeys =
    modelGroups === null || missingUserKeyProviders.length > 0;
  const endpoint = router
    ? routerChatCompletionsEndpoint(ROUTING_URL, router.id, router.is_default)
    : "";
  const curlExample = endpoint
    ? `curl -X POST "${endpoint}" \\
  -H "Authorization: Bearer <ROUTING_API_KEY>" \\
  -H "Content-Type: application/json" \\
  -d '{
    "model": "dari/routing",
    "messages": [
      {
        "role": "user",
        "content": "Hello from Dari"
      }
    ]
  }'`
    : "";
  const customError =
    strategy === "custom"
      ? validateCustomForm(custom, modelThinkingLevels)
      : null;
  const customConfig =
    strategy === "custom"
      ? buildCustomConfig(custom, modelThinkingLevels)
      : null;
  const routingValid = strategy === "dari" || customError === null;
  const hasChanges = router
    ? name.trim() !== router.name ||
      !thinkingLevelMapsEqual(
        modelThinkingLevels,
        router.model_thinking_levels,
      ) ||
      !sameIdSet(fastModels, router.fast_models) ||
      JSON.stringify(modelProviders) !== JSON.stringify(router.model_providers) ||
      primaryRetries !== router.primary_retries ||
      modelFallbackEnabled !== router.model_fallback_enabled ||
      fallbackRequiresDifferentProvider !==
        router.fallback_requires_different_provider ||
      speculativeRouting !== router.speculative_routing ||
      personalOAuthEnabled !== router.personal_oauth_enabled ||
      personalOAuthFallbackEnabled !==
        router.personal_oauth_fallback_enabled ||
      !sameFallbacks(
        subscriptionFallbackModels,
        router.subscription_fallback_models ?? {},
      ) ||
      evalScoreImputation !== router.eval_score_imputation ||
      imageCapabilityFiltering !== router.image_capability_filtering ||
      allowLongContext !== (router.allow_long_context ?? false) ||
      !sameOrderedIds(evalIds, router.evals.map((evalCard) => evalCard.id)) ||
      strategy !== router.routing_strategy ||
      (strategy === "custom" &&
        !customConfigsEqual(customConfig, router.custom_config)) ||
      !outputTokenOverridesEqual(
        prunedOutputTokenOverrides(
          outputTokenOverrides,
          models,
          modelThinkingLevels,
        ),
        router.model_output_token_overrides ?? {},
      ) ||
      providerCredentialsHaveChanges
    : false;

  function handleModelThinkingLevelsChange(
    next: Record<string, ReasoningEffort[]>,
  ) {
    setModelThinkingLevels(next);
  }

  async function handleCopy(target: "curl" | "endpoint", value: string) {
    if (!value) return;
    setCopyError(null);
    const copied = await copyTextToClipboard(value);
    if (!copied) {
      setCopyError(
        "Could not copy to clipboard. Select the text and copy it manually."
      );
      return;
    }
    setCopiedValue(target);
    window.setTimeout(() => {
      setCopiedValue((current) => (current === target ? null : current));
    }, 2000);
  }

  async function handleCopyCurl() {
    await handleCopy("curl", curlExample);
  }

  async function handleCopyEndpoint() {
    await handleCopy("endpoint", endpoint);
  }

  async function handleSave(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (
      !router ||
      !name.trim() ||
      models.length === 0 ||
      missingUserProviderKeys ||
      !routingValid
    ) {
      return;
    }
    setSaving(true);
    setSaveError(null);
    try {
      const updated = await updateRouter(ctx.currentOrg.id, router.id, {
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
        subscription_fallback_models:
          !personalOAuthEnabled || personalOAuthFallbackEnabled
          ? undefined
          : {
              ...subscriptionFallbackModels,
              ...Object.fromEntries(
                Object.keys(router.subscription_fallback_models ?? {})
                  .filter((model) => !(model in subscriptionFallbackModels))
                  .map((model) => [model, null]),
              ),
            },
        eval_score_imputation: evalScoreImputation,
        image_capability_filtering: imageCapabilityFiltering,
        allow_long_context: allowLongContext,
      });
      setRouter(updated);
      setName(updated.name);
      setModelThinkingLevels(updated.model_thinking_levels);
      setFastModels(updated.fast_models);
      setModelProviders(updated.model_providers);
      setEvalScoreImputation(updated.eval_score_imputation);
      setImageCapabilityFiltering(updated.image_capability_filtering);
      setAllowLongContext(updated.allow_long_context ?? false);
      setPrimaryRetries(updated.primary_retries);
      setModelFallbackEnabled(updated.model_fallback_enabled);
      setFallbackRequiresDifferentProvider(
        updated.fallback_requires_different_provider
      );
      setSpeculativeRouting(updated.speculative_routing);
      setPersonalOAuthEnabled(updated.personal_oauth_enabled);
      setPersonalOAuthFallbackEnabled(
        updated.personal_oauth_fallback_enabled
      );
      setSubscriptionFallbackModels(updated.subscription_fallback_models ?? {});
      setEvalIds(updated.evals.map((evalCard) => evalCard.id));
      setStrategy(updated.routing_strategy);
      setCustom(customFormStateFromConfig(updated.custom_config));
      setOutputTokenOverrides(updated.model_output_token_overrides ?? {});
    } catch (e) {
      setSaveError(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }

  async function handleLoadMoreRequests() {
    if (!router || requestsNextOffset === null) return;
    const generation = requestsGeneration.current;
    setRequestsLoadingMore(true);
    setRequestsError(null);
    try {
      const page = await listRouterRequests(ctx.currentOrg.id, router.id, {
        limit: REQUESTS_PAGE_SIZE,
        offset: requestsNextOffset,
      });
      if (generation !== requestsGeneration.current) return;
      setRequests((current) => {
        // Offsets shift as new requests arrive; drop rows already shown.
        const seen = new Set(current.map((item) => item.id));
        return [...current, ...page.requests.filter((item) => !seen.has(item.id))];
      });
      setRequestsNextOffset(page.next_offset);
    } catch (e) {
      if (generation === requestsGeneration.current) {
        setRequestsError(e instanceof Error ? e.message : String(e));
      }
    } finally {
      setRequestsLoadingMore(false);
    }
  }


  async function handleDelete() {
    if (!router) return;
    setDeleting(true);
    setDeleteError(null);
    try {
      await deleteRouter(ctx.currentOrg.id, router.id);
      navigate("/routers");
    } catch (e) {
      setDeleteError(errorMessage(e));
      setDeleting(false);
    }
  }

  async function handleSetDefault() {
    if (!router) return;
    setSettingDefault(true);
    setDefaultError(null);
    try {
      const updated = await setDefaultRouter(ctx.currentOrg.id, router.id);
      setDefaultError(null);
      setRouter(updated);
      setSettingDefault(false);
    } catch (e) {
      setDefaultError(errorMessage(e));
      setSettingDefault(false);
    }
  }

  if (error) return <div className="px-6 py-6 text-sm text-muted-foreground">{error}</div>;
  if (!router) {
    return (
      <div className="px-6 py-6 text-sm text-muted-foreground" aria-live="polite">
        Loading Router…
      </div>
    );
  }

  return (
    <div className="px-6 py-6">
      <Link to="/routers" className="mb-4 inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="h-4 w-4" />
        Routers
      </Link>

      <form id="router-settings-form" onSubmit={handleSave} className="contents" />

      <div className="sticky top-0 z-20 -mx-6 mb-4 flex flex-col gap-4 border-b border-border bg-background/95 px-6 py-3 backdrop-blur supports-[backdrop-filter]:bg-background/80 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <h1 className="truncate text-xl font-medium">{router.name}</h1>
            {router.is_default ? (
              <span className="shrink-0 border border-brand/40 bg-brand/10 px-1.5 py-0.5 text-[10px] leading-none text-brand">
                Default
              </span>
            ) : null}
          </div>
          <p className="mt-1 font-mono text-xs text-muted-foreground">{router.id}</p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {!router.is_default ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={settingDefault || saving || deleting || hasChanges}
              onClick={handleSetDefault}
            >
              {settingDefault ? "Setting…" : "Set As Default"}
            </Button>
          ) : null}
          {hasChanges ? (
            <Button
              type="submit"
              form="router-settings-form"
              size="sm"
              disabled={
                saving ||
                !name.trim() ||
                models.length === 0 ||
                missingUserProviderKeys ||
                !routingValid
              }
              className="w-fit shrink-0"
            >
              {saving ? "Saving…" : "Save"}
            </Button>
          ) : null}
        </div>
      </div>

      <div className="mb-6 flex gap-6 border-b border-border">
        {TABS.map((item) => (
          <TabButton
            key={item.key}
            active={item.key === tab}
            onClick={() => setTab(item.key)}
          >
            {item.label}
          </TabButton>
        ))}
      </div>

      {tab === "general" ? (
        <div>
          <Input
            form="router-settings-form"
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="Router Name"
            disabled={saving}
            className="h-8 max-w-sm px-2 text-sm"
          />

          {modelsSupportPersonalSubscriptions(models) ? (
            <>
              <Separator className="my-6" />
              <div className="max-w-xl space-y-4">
                <RouterPersonalOAuthField
                  checked={personalOAuthEnabled}
                  onCheckedChange={setPersonalOAuthEnabled}
                  disabled={saving}
                  id="router-detail-personal-oauth"
                />
                {personalOAuthEnabled ? (
                  <RouterPersonalOAuthFallbackField
                    checked={personalOAuthFallbackEnabled}
                    onCheckedChange={setPersonalOAuthFallbackEnabled}
                    disabled={saving}
                    id="router-detail-personal-oauth-fallback"
                  />
                ) : null}
              </div>
            </>
          ) : null}

          <Separator className="my-6" />

          <div className="space-y-2">
            <div className="relative">
              <pre className="min-w-0 overflow-x-auto whitespace-pre border border-border bg-muted/40 px-3 py-2 pr-12 font-mono text-xs text-foreground">
                <code>{curlExample || "Routing URL Not Configured"}</code>
              </pre>
              {curlExample ? (
                <CopyIconButton
                  copied={copiedValue === "curl"}
                  onClick={handleCopyCurl}
                  label="Copy cURL Command"
                  className="absolute right-1.5 top-1.5 border border-border bg-background"
                />
              ) : null}
            </div>
            {endpoint ? (
              <p className="min-w-0 text-xs text-muted-foreground">
                Endpoint URL:{" "}
                <code className="break-all font-mono text-foreground">
                  {endpoint}
                </code>
                <CopyIconButton
                  copied={copiedValue === "endpoint"}
                  onClick={handleCopyEndpoint}
                  label="Copy Endpoint URL"
                  className="ml-1 h-5 -translate-y-[0.5px] px-1 align-middle"
                />
              </p>
            ) : null}
            <p className="text-xs text-muted-foreground">
              Need a key? Create a Routing key in{" "}
              <Link to="/api-keys" className="text-foreground underline underline-offset-2">
                API Keys
              </Link>
              .
            </p>
            {copyError ? (
              <p className="text-xs text-destructive">{copyError}</p>
            ) : null}
          </div>

          <Separator className="my-6" />

          {router.is_default ? (
            <p className="text-xs text-muted-foreground">
              Choose another default router before deleting this router.
            </p>
          ) : (
            <Button
              type="button"
              variant="destructive"
              size="sm"
              onClick={() => setDeleteOpen(true)}
            >
              <Trash2 className="mr-2 h-3.5 w-3.5" />
              Delete Router
            </Button>
          )}
        </div>
      ) : null}

      {tab === "models" ? (
        <RouterModelsKeysSection
          modelGroups={modelGroups}
          modelCatalogError={modelCatalogError}
          modelThinkingLevels={modelThinkingLevels}
          onModelThinkingLevelsChange={handleModelThinkingLevelsChange}
          fastModels={fastModels}
          onFastModelsChange={setFastModels}
          modelProviders={modelProviders}
          onModelProvidersChange={setModelProviders}
          credentials={credentials}
          credentialsError={credentialsError}
          providerCredentialIds={providerCredentialIds}
          providerKeyModes={providerKeyModes}
          onProviderCredentialChange={handleProviderCredentialChange}
          onProviderKeyModeChange={handleProviderKeyModeChange}
          missingUserKeyProviders={missingUserKeyProviders}
          missingKeysAction="save this router"
          subscriptionFallbackModels={
            personalOAuthEnabled && !personalOAuthFallbackEnabled
              ? subscriptionFallbackModels
              : null
          }
          onSubscriptionFallbackModelsChange={setSubscriptionFallbackModels}
          disabled={saving}
        />
      ) : null}

      {tab === "evals" ? (
        <RouterEvalsSection
          organizationId={ctx.currentOrg.id}
          evals={evals}
          evalsError={evalsError}
          evalIds={evalIds}
          onEvalIdsChange={setEvalIds}
          evalScoreImputation={evalScoreImputation}
          onEvalScoreImputationChange={setEvalScoreImputation}
          modelThinkingLevels={modelThinkingLevels}
          disabled={saving}
        />
      ) : null}

      {tab === "routing" ? (
        <div className="space-y-6">
          <RouterRoutingSection
            models={models}
            modelGroups={modelGroups}
            strategy={strategy}
            onStrategyChange={setStrategy}
            modelThinkingLevels={modelThinkingLevels}
            custom={custom}
            onCustomChange={setCustom}
            disabled={saving}
          />
          <RouterAdvancedSettings
            idPrefix="router-detail"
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
            imageCapabilityFiltering={imageCapabilityFiltering}
            allowLongContext={allowLongContext}
            onAllowLongContextChange={setAllowLongContext}
            onImageCapabilityFilteringChange={setImageCapabilityFiltering}
            models={models}
            modelGroups={modelGroups}
            modelThinkingLevels={modelThinkingLevels}
            outputTokenOverrides={outputTokenOverrides}
            onOutputTokenOverridesChange={setOutputTokenOverrides}
            disabled={saving}
          />
        </div>
      ) : null}

      {tab === "requests" ? (
        <RouterRequestsPanel
          requests={requests}
          loading={requestsLoading}
          loadingMore={requestsLoadingMore}
          error={requestsError}
          nextOffset={requestsNextOffset}
          onLoadMore={handleLoadMoreRequests}
        />
      ) : null}

      {saveError && (
        <div className="mt-4 border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {saveError}
        </div>
      )}

      {defaultError && (
        <div className="mt-4 border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {defaultError}
        </div>
      )}

      <ConfirmDialog
        open={deleteOpen}
        onOpenChange={(open) => {
          if (!deleting) {
            setDeleteOpen(open);
            if (!open) setDeleteError(null);
          }
        }}
        title={`Delete ${router.name}?`}
        description="Clients using this router endpoint will stop working. This cannot be undone."
        confirmLabel="Delete"
        cancelLabel="Cancel"
        variant="destructive"
        confirming={deleting}
        onConfirm={handleDelete}
        error={deleteError}
      />
    </div>
  );
}

function RouterRequestsPanel({
  requests,
  loading,
  loadingMore,
  error,
  nextOffset,
  onLoadMore,
}: {
  requests: RouterRequest[];
  loading: boolean;
  loadingMore: boolean;
  error: string | null;
  nextOffset: number | null;
  onLoadMore: () => void;
}) {
  return (
    <div className="space-y-4">
      <div>
        <h2 className="text-base font-medium">Recent Requests</h2>
        <p className="mt-1 text-sm text-muted-foreground">
          Request metadata, routing decisions, token usage, and errors for this
          router. Retained request input is available while content retention is
          enabled.
        </p>
      </div>

      {loading ? (
        <div
          className="border border-border bg-muted/20 p-4 text-sm text-muted-foreground"
          aria-live="polite"
        >
          Loading Requests…
        </div>
      ) : null}

      {error ? (
        <div className="border border-destructive/50 bg-destructive/10 p-3 text-sm text-destructive">
          {error}
        </div>
      ) : null}

      {!loading && !error && requests.length === 0 ? (
        <div className="border border-border bg-muted/20 p-4 text-sm text-muted-foreground">
          No routed requests have been recorded yet.
        </div>
      ) : null}

      {requests.length > 0 ? (
        <div className="divide-y divide-border border border-border">
          {requests.map((request) => (
            <div
              key={request.id}
              className="grid w-full gap-3 px-3 py-3 sm:grid-cols-[1fr_auto_auto] sm:items-center"
            >
              <span className="min-w-0">
                <span className="flex flex-wrap items-center gap-2">
                  <span className="font-mono text-sm text-foreground">
                    {request.selected_model ?? "No Model Selected"}
                  </span>
                  <StatusPill status={request.status} />
                  {request.zdr ? (
                    <span className="rounded bg-muted px-1.5 py-0.5 text-xs text-muted-foreground">
                      ZDR
                    </span>
                  ) : null}
                </span>
                <span className="mt-1 block truncate text-xs text-muted-foreground">
                  {formatDateTime(request.received_at)}
                  {request.error_code ? ` · ${request.error_code}` : ""}
                </span>
              </span>
              <span className="text-xs text-muted-foreground">
                {formatDuration(request.total_latency_ms)}
              </span>
              <Button asChild variant="outline" size="sm">
                <Link
                  to={`/activity/conversations/${encodeURIComponent(request.id)}?step=${encodeURIComponent(request.id)}`}
                >
                  View In Activity
                </Link>
              </Button>
            </div>
          ))}
        </div>
      ) : null}

      {nextOffset !== null ? (
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={onLoadMore}
          disabled={loadingMore}
        >
          {loadingMore ? "Loading…" : "Load More"}
        </Button>
      ) : null}
    </div>
  );
}

function StatusPill({ status }: { status: RouterRequest["status"] }) {
  const label =
    status === "completed"
      ? "Completed"
      : status === "selector_error"
        ? "Selector Error"
        : status === "provider_error"
          ? "Provider Error"
          : "Aborted";
  const className =
    status === "completed"
      ? "border-brand/40 bg-brand/10 text-brand"
      : status === "aborted"
        ? "border-amber-500/40 bg-amber-500/10 text-amber-700"
        : "border-destructive/40 bg-destructive/10 text-destructive";
  return (
    <span className={`rounded border px-1.5 py-0.5 text-xs ${className}`}>
      {label}
    </span>
  );
}

function CopyIconButton({
  copied,
  onClick,
  label,
  className,
}: {
  copied: boolean;
  onClick: () => void;
  label: string;
  className?: string;
}) {
  return (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      onClick={onClick}
      aria-label={label}
      className={cn(
        "h-7 gap-1.5 px-1.5 text-xs text-muted-foreground hover:text-foreground",
        copied && "text-brand hover:text-brand",
        className
      )}
    >
      {copied ? (
        <>
          <Check className="h-3.5 w-3.5" />
          Copied!
        </>
      ) : (
        <Copy className="h-3.5 w-3.5" />
      )}
      <span aria-live="polite" className="sr-only">
        {copied ? "Copied To Clipboard" : ""}
      </span>
    </Button>
  );
}


function thinkingLevelMapsEqual(
  a: Record<string, ReasoningEffort[]>,
  b: Record<string, ReasoningEffort[]>,
): boolean {
  const aModels = Object.keys(a);
  const bModels = Object.keys(b);
  if (aModels.length !== bModels.length) return false;
  return aModels.every((model) => {
    const aLevels = a[model];
    const bLevels = b[model];
    return (
      bLevels !== undefined &&
      aLevels.length === bLevels.length &&
      aLevels.every((level) => bLevels.includes(level))
    );
  });
}

function sameOrderedIds(a: string[], b: string[]): boolean {
  if (a.length !== b.length) return false;
  return a.every((item, index) => item === b[index]);
}

function sameIdSet(a: string[], b: string[]): boolean {
  if (a.length !== b.length) return false;
  const expected = new Set(b);
  return a.every((item) => expected.has(item));
}

function sameFallbacks(
  a: Record<string, SubscriptionFallbackModel>,
  b: Record<string, SubscriptionFallbackModel>,
): boolean {
  const keys = Object.keys(a);
  if (keys.length !== Object.keys(b).length) return false;
  return keys.every((key) => {
    const left = a[key];
    const right = b[key];
    return (
      right !== undefined &&
      left.model === right.model &&
      left.provider === right.provider &&
      left.thinking_level === right.thinking_level &&
      left.fast_mode === right.fast_mode
    );
  });
}
