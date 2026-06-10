import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useOutletContext, useParams } from "react-router-dom";
import { ArrowLeft, Check, Copy, Trash2 } from "lucide-react";

import {
  RouterModelsKeysSection,
  RouterRoutingSection,
} from "@/components/RouterFormSections";
import { TabButton } from "@/components/TabButton";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import { useEvals } from "@/hooks/useEvals";
import { useRouterModelCatalog } from "@/hooks/useRouterModelCatalog";
import {
  deleteRouter,
  getRouter,
  updateRouter,
  type ProviderKeySource,
  type Router as ModelRouter,
  type RoutingStrategy,
} from "@/lib/auth";
import {
  buildHeuristicConfig,
  heuristicConfigsEqual,
  heuristicFormStateFromConfig,
  validateHeuristicForm,
} from "@/lib/routerHeuristics";
import { ROUTING_URL } from "@/lib/env";
import { cn } from "@/lib/utils";
import type { AppContext } from "@/routes/AppLayout";
import { providersForModels } from "@/routes/routerModels";

const TABS = [
  { key: "general", label: "General" },
  { key: "models", label: "Models & Keys" },
  { key: "routing", label: "Routing" },
] as const;

type TabKey = (typeof TABS)[number]["key"];

export default function RouterDetail() {
  const { routerId } = useParams();
  const ctx = useOutletContext<AppContext>();
  const navigate = useNavigate();
  const [tab, setTab] = useState<TabKey>("general");
  const [router, setRouter] = useState<ModelRouter | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [models, setModels] = useState<string[]>([]);
  const [providerKeys, setProviderKeys] = useState<Record<string, string>>({});
  const [providerKeySources, setProviderKeySources] = useState<
    Record<string, ProviderKeySource>
  >({});
  const [evalIds, setEvalIds] = useState<string[]>([]);
  const [strategy, setStrategy] = useState<RoutingStrategy>("slm");
  const [heuristic, setHeuristic] = useState(heuristicFormStateFromConfig(null));
  const { evals, error: evalsError } = useEvals(ctx.currentOrg.id);
  const [zdr, setZdr] = useState(false);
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

  useEffect(() => {
    if (!routerId) return;
    let cancelled = false;
    getRouter(ctx.currentOrg.id, routerId)
      .then((item) => {
        if (cancelled) return;
        setRouter(item);
        setName(item.name);
        setModels(item.enabled_models);
        setEvalIds(item.evals.map((evalCard) => evalCard.id));
        setZdr(item.zdr);
        setStrategy(item.routing_strategy);
        setHeuristic(heuristicFormStateFromConfig(item.heuristic_config));
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentOrg.id, routerId]);

  const providers = providersForModels(models, modelGroups);
  const providerSource = (provider: string): ProviderKeySource =>
    providerKeySources[provider] ??
    router?.provider_key_sources[provider] ??
    "managed";
  const resolvedProviderKeySources = Object.fromEntries(
    providers.map((provider) => [provider, providerSource(provider)])
  );
  const configuredUserKeyProviders = router
    ? router.providers.filter(
        (provider) => router.provider_key_sources[provider] === "user"
      )
    : [];
  const missingUserKeyProviders = router
    ? providers.filter(
        (provider) =>
          providerSource(provider) === "user" &&
          router.provider_key_sources[provider] !== "user" &&
          !providerKeys[provider]?.trim()
      )
    : [];
  const missingUserProviderKeys = missingUserKeyProviders.length > 0;
  const endpoint =
    router && ROUTING_URL ? `${ROUTING_URL}/${router.id}/chat/completions` : "";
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
  const heuristicError =
    strategy === "heuristic" ? validateHeuristicForm(heuristic, evalIds) : null;
  const heuristicConfig =
    strategy === "heuristic" ? buildHeuristicConfig(heuristic, evalIds) : null;
  const routingValid = strategy === "slm" || heuristicError === null;
  const hasChanges = router
    ? name.trim() !== router.name ||
      !sameIdSet(models, router.enabled_models) ||
      !sameOrderedIds(evalIds, router.evals.map((evalCard) => evalCard.id)) ||
      zdr !== router.zdr ||
      strategy !== router.routing_strategy ||
      (strategy === "heuristic" &&
        !heuristicConfigsEqual(heuristicConfig, router.heuristic_config)) ||
      providers.some(
        (provider) => providerSource(provider) !== router.provider_key_sources[provider]
      ) ||
      Object.values(providerKeys).some((key) => key.trim() !== "")
    : false;

  function handleProviderKeyChange(provider: string, value: string) {
    setProviderKeys((current) => ({ ...current, [provider]: value }));
  }

  function handleProviderKeySourceChange(
    provider: string,
    source: ProviderKeySource
  ) {
    setProviderKeySources((current) => ({ ...current, [provider]: source }));
  }

  async function handleCopy(
    target: "curl" | "endpoint",
    value: string
  ) {
    if (!value) return;
    setCopyError(null);
    try {
      await copyText(value);
      setCopiedValue(target);
      window.setTimeout(() => {
        setCopiedValue((current) => (current === target ? null : current));
      }, 2000);
    } catch {
      setCopyError("Could not copy to clipboard. Select the text and copy it manually.");
    }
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
        provider_keys: Object.fromEntries(
          providers
            .filter((provider) => providerSource(provider) === "user")
            .map((provider) => [provider, providerKeys[provider]?.trim() ?? ""])
            .filter(([, key]) => key !== "")
        ),
        provider_key_sources: resolvedProviderKeySources,
        zdr,
        eval_ids: evalIds,
        routing_strategy: strategy,
        heuristic_config: heuristicConfig ?? undefined,
      });
      setRouter(updated);
      setName(updated.name);
      setModels(updated.enabled_models);
      setEvalIds(updated.evals.map((evalCard) => evalCard.id));
      setZdr(updated.zdr);
      setStrategy(updated.routing_strategy);
      setHeuristic(heuristicFormStateFromConfig(updated.heuristic_config));
      setProviderKeys({});
      setProviderKeySources({});
    } catch (e) {
      setSaveError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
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
      setDeleteError(e instanceof Error ? e.message : String(e));
      setDeleting(false);
    }
  }

  if (error) return <div className="px-6 py-6 text-sm text-muted-foreground">{error}</div>;
  if (!router) {
    return (
      <div className="px-6 py-6 text-sm text-muted-foreground" aria-live="polite">
        Loading router…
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
          <h1 className="truncate text-xl font-medium">{router.name}</h1>
          <p className="mt-1 font-mono text-xs text-muted-foreground">{router.id}</p>
        </div>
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
            placeholder="Router name"
            disabled={saving}
            className="h-8 max-w-sm px-2 text-sm"
          />

          <Separator className="my-6" />

          <div className="space-y-2">
            <div className="relative">
              <pre className="min-w-0 overflow-x-auto whitespace-pre border border-border bg-muted/40 px-3 py-2 pr-12 font-mono text-xs text-foreground">
                <code>{curlExample || "Routing URL not configured"}</code>
              </pre>
              {curlExample ? (
                <CopyIconButton
                  copied={copiedValue === "curl"}
                  onClick={handleCopyCurl}
                  label="Copy curl command"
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
                  label="Copy endpoint URL"
                  className="ml-1 h-5 -translate-y-[0.5px] px-1 align-middle"
                />
              </p>
            ) : null}
            <p className="text-xs text-muted-foreground">
              Need a key? Create a Routing-scoped key in{" "}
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

          <div>
            <h2 className="text-sm font-medium">Data retention</h2>
            <p className="mb-3 mt-1 text-sm text-muted-foreground">
              Control whether Dari stores routed request and response content.
            </p>
            <label className="flex cursor-pointer items-start gap-2.5">
              <Checkbox
                form="router-settings-form"
                checked={zdr}
                onChange={(event) => setZdr(event.target.checked)}
                disabled={saving}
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

          <Separator className="my-6" />

          <Button
            type="button"
            variant="destructive"
            size="sm"
            onClick={() => setDeleteOpen(true)}
          >
            <Trash2 className="mr-2 h-3.5 w-3.5" />
            Delete Router
          </Button>
        </div>
      ) : null}

      {tab === "models" ? (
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
          missingKeysAction="save this router"
          configuredUserKeyProviders={configuredUserKeyProviders}
          disabled={saving}
          formId="router-settings-form"
        />
      ) : null}

      {tab === "routing" ? (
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
          disabled={saving}
        />
      ) : null}

      {saveError && (
        <div className="mt-4 border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {saveError}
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
        {copied ? "Copied to clipboard" : ""}
      </span>
    </Button>
  );
}

async function copyText(value: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(value);
    return;
  } catch {
    const textarea = document.createElement("textarea");
    textarea.value = value;
    textarea.setAttribute("readonly", "");
    textarea.style.position = "fixed";
    textarea.style.left = "-9999px";
    document.body.appendChild(textarea);
    textarea.select();
    document.execCommand("copy");
    document.body.removeChild(textarea);
  }
}

function sameIdSet(a: string[], b: string[]): boolean {
  if (a.length !== b.length) return false;
  const left = new Set(a);
  const right = new Set(b);
  if (left.size !== right.size) return false;
  return [...left].every((item) => right.has(item));
}

function sameOrderedIds(a: string[], b: string[]): boolean {
  if (a.length !== b.length) return false;
  return a.every((item, index) => item === b[index]);
}
