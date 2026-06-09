import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useOutletContext, useParams } from "react-router-dom";
import { ArrowLeft, Check, Copy, Pencil, Trash2 } from "lucide-react";

import { RouterEvalChecklist } from "@/components/RouterEvalChecklist";
import {
  RouterProviderKeysFields,
  RouterSectionHeader,
} from "@/components/RouterFormSections";
import { RouterModelChecklist } from "@/components/RouterModelChecklist";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import { useRouterModelCatalog } from "@/hooks/useRouterModelCatalog";
import {
  deleteRouter,
  getRouter,
  listEvals,
  updateRouter,
  type EvalSummary,
  type ProviderKeySource,
  type Router as ModelRouter,
} from "@/lib/auth";
import { ROUTING_URL } from "@/lib/env";
import type { AppContext } from "@/routes/AppLayout";
import { providerLabel, providersForModels } from "@/routes/routerModels";

export default function RouterDetail() {
  const { routerId } = useParams();
  const ctx = useOutletContext<AppContext>();
  const navigate = useNavigate();
  const [router, setRouter] = useState<ModelRouter | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [name, setName] = useState("");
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
  const [editingName, setEditingName] = useState(false);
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
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentOrg.id, routerId]);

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
  const providerSource = (provider: string): ProviderKeySource =>
    providerKeySources[provider] ??
    router?.provider_key_sources[provider] ??
    "managed";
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
  const hasChanges = router
    ? name.trim() !== router.name ||
      !sameIdSet(models, router.enabled_models) ||
      !sameOrderedIds(evalIds, router.evals.map((evalCard) => evalCard.id)) ||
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
    if (!router || !name.trim() || models.length === 0 || missingUserProviderKeys) {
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
        provider_key_sources: Object.fromEntries(
          providers.map((provider) => [provider, providerSource(provider)])
        ),
        eval_ids: evalIds,
      });
      setRouter(updated);
      setName(updated.name);
      setModels(updated.enabled_models);
      setEvalIds(updated.evals.map((evalCard) => evalCard.id));
      setProviderKeys({});
      setProviderKeySources({});
      setEditingName(false);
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

      <div className="sticky top-0 z-20 -mx-6 mb-6 flex flex-col gap-4 border-b border-border bg-background/95 px-6 py-3 backdrop-blur supports-[backdrop-filter]:bg-background/80 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <div className="flex min-h-8 items-center gap-2">
            {editingName ? (
              <Input
                form="router-settings-form"
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder="Router name"
                disabled={saving}
                className="h-8 max-w-sm px-2 text-xl font-medium"
                autoFocus
              />
            ) : (
              <h1 className="truncate text-xl font-medium">{router.name}</h1>
            )}
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => setEditingName(true)}
              disabled={saving || editingName}
              className="h-7 w-7 shrink-0 p-0 text-muted-foreground hover:text-foreground"
              aria-label="Edit router name"
            >
              <Pencil className="h-3.5 w-3.5" />
            </Button>
          </div>
          <p className="mt-1 font-mono text-xs text-muted-foreground">{router.id}</p>
        </div>
        {hasChanges ? (
          <Button
            type="submit"
            form="router-settings-form"
            size="sm"
            disabled={saving || !name.trim() || models.length === 0 || missingUserProviderKeys}
            className="w-fit shrink-0"
          >
            {saving ? "Saving…" : "Save"}
          </Button>
        ) : null}
      </div>

      <div>
        <RouterSectionHeader
          title="Endpoint"
          description="Send OpenAI-compatible requests here with a routing-scoped API key."
        />
        <div className="space-y-2">
          <div className="flex flex-col gap-2 sm:flex-row sm:items-start">
            <pre className="min-w-0 flex-1 overflow-x-auto whitespace-pre border border-border bg-muted/40 px-3 py-2 font-mono text-xs text-foreground">
              <code>{curlExample || "Routing URL not configured"}</code>
            </pre>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={handleCopyCurl}
              className="w-fit shrink-0"
              disabled={!curlExample}
            >
              {copiedValue === "curl" ? (
                <>
                  <Check className="mr-1.5 h-3 w-3 text-brand" />
                  Copied
                </>
              ) : (
                <>
                  <Copy className="mr-1.5 h-3 w-3" />
                  Copy curl
                </>
              )}
            </Button>
          </div>
          {endpoint ? (
            <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
              <p className="min-w-0 flex-1 text-xs text-muted-foreground">
                Endpoint URL:{" "}
                <code className="break-all font-mono text-foreground">
                  {endpoint}
                </code>
              </p>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={handleCopyEndpoint}
                className="w-fit shrink-0"
              >
                {copiedValue === "endpoint" ? (
                  <>
                    <Check className="mr-1.5 h-3 w-3 text-brand" />
                    Copied
                  </>
                ) : (
                  <>
                    <Copy className="mr-1.5 h-3 w-3" />
                    Copy endpoint
                  </>
                )}
              </Button>
            </div>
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
            disabled={saving}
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
            disabled={saving}
          />
        )}

        <Separator className="my-6" />

        <RouterSectionHeader
          title="Keys"
          description="Choose Managed keys or your own provider key for each enabled provider. Blank fields keep existing user-supplied keys."
        />
        <RouterProviderKeysFields
          providers={providers}
          providerKeys={providerKeys}
          providerKeySources={Object.fromEntries(
            providers.map((provider) => [provider, providerSource(provider)])
          )}
          onProviderKeyChange={handleProviderKeyChange}
          onProviderKeySourceChange={handleProviderKeySourceChange}
          disabled={saving}
          configuredProviders={router.providers}
          configuredProviderSources={router.provider_key_sources}
          formId="router-settings-form"
        />
        {missingUserProviderKeys ? (
          <p className="mt-3 text-xs text-destructive">
            Add keys for {formatProviderNames(missingUserKeyProviders)} to save
            this router.
          </p>
        ) : null}

        {saveError && (
          <div className="mt-4 border border-destructive/50 bg-destructive/10 p-3 text-sm">
            {saveError}
          </div>
        )}

        <Separator className="my-6" />

        <RouterSectionHeader
          title="Danger Zone"
          description="Deletes this router endpoint. Clients using it will stop working."
        />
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

function formatProviderNames(providers: string[]): string {
  return providers.map(providerLabel).join(", ");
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
