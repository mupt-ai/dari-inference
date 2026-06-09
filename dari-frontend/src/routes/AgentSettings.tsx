import { type FormEvent, useEffect, useState } from "react";
import { useNavigate, useOutletContext, useParams } from "react-router-dom";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { Check, Copy, Pencil, Plus, RefreshCw, Trash2, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { DropdownSelect } from "@/components/ui/dropdown-select";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import { apiFetch } from "@/lib/api";
import {
  deleteAgent,
  getAgentModelBackend,
  listRouters,
  updateAgentModelBackend,
  type AgentModelBackendResponse,
  type Router as ModelRouter,
} from "@/lib/auth";
import { cn } from "@/lib/utils";
import { AgentLayout } from "@/routes/AgentLayout";
import type { AppContext } from "@/routes/AppLayout";

type WebhookEventType = string;

type WebhookEventOption = {
  value: WebhookEventType;
  label: string;
  description: string;
};

type WebhookConfig = {
  webhook_url: string | null;
  signing_enabled: boolean;
  event_types: WebhookEventType[];
  event_type_options: WebhookEventOption[];
  default_event_types: WebhookEventType[];
  signing_secret: string | null;
};

export default function AgentSettings() {
  const ctx = useOutletContext<AppContext>();
  const navigate = useNavigate();
  const { agentId } = useParams<{ agentId: string }>();
  const [config, setConfig] = useState<WebhookConfig | null>(null);
  const [modelBackend, setModelBackend] =
    useState<AgentModelBackendResponse | null>(null);
  const [routers, setRouters] = useState<ModelRouter[] | null>(null);
  const [modelBackendError, setModelBackendError] = useState<string | null>(null);
  const [modelBackendSaving, setModelBackendSaving] = useState(false);
  const [draftModelBackend, setDraftModelBackend] = useState("direct");
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [secret, setSecret] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(false);
  const [draftUrl, setDraftUrl] = useState("");
  const [draftEventTypes, setDraftEventTypes] = useState<WebhookEventType[]>([]);
  const [confirmRemoveOpen, setConfirmRemoveOpen] = useState(false);
  const [confirmRotateOpen, setConfirmRotateOpen] = useState(false);
  const [confirmDeleteOpen, setConfirmDeleteOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const canManageModelBackend =
    ctx.currentOrg.role === "owner" || ctx.currentOrg.role === "admin";

  useEffect(() => {
    if (!agentId) return;
    let cancelled = false;
    setConfig(null);
    setError(null);
    apiFetch<WebhookConfig>(
      `/v1/organizations/${ctx.currentOrg.id}/agents/${agentId}/webhook`
    )
      .then((resp) => {
        if (!cancelled) setConfig(resp);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentOrg.id, agentId]);

  useEffect(() => {
    if (!agentId) return;
    if (!canManageModelBackend) {
      setModelBackend(null);
      setRouters([]);
      setModelBackendError(null);
      setDraftModelBackend("direct");
      return;
    }
    let cancelled = false;
    setModelBackend(null);
    setRouters(null);
    setModelBackendError(null);
    getAgentModelBackend(ctx.currentOrg.id, agentId)
      .then((backendResp) => {
        if (cancelled) return;
        setModelBackend(backendResp);
        setDraftModelBackend(modelBackendValue(backendResp));
      })
      .catch((e) => {
        if (!cancelled) {
          setModelBackendError(e instanceof Error ? e.message : String(e));
        }
      });
    listRouters(ctx.currentOrg.id)
      .then((routersResp) => {
        if (!cancelled) setRouters(routersResp);
      })
      .catch(() => {
        if (!cancelled) setRouters([]);
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentOrg.id, agentId, canManageModelBackend]);

  function startEditing() {
    setDraftUrl(config?.webhook_url ?? "");
    setDraftEventTypes(
      config?.event_types.length
        ? config.event_types
        : config?.default_event_types ?? []
    );
    setError(null);
    setInfo(null);
    setSecret(null);
    setEditing(true);
  }

  function cancelEditing() {
    setEditing(false);
    setDraftUrl("");
    setDraftEventTypes([]);
  }

  function toggleDraftEventType(eventType: WebhookEventType) {
    setDraftEventTypes((current) =>
      current.includes(eventType)
        ? current.filter((value) => value !== eventType)
        : [...current, eventType]
    );
  }

  async function handleSubmitUrl(e: FormEvent) {
    e.preventDefault();
    if (!agentId) return;
    const trimmed = draftUrl.trim();
    if (!trimmed) return;
    setBusy(true);
    setError(null);
    setInfo(null);
    setSecret(null);
    try {
      const resp = await apiFetch<WebhookConfig>(
        `/v1/organizations/${ctx.currentOrg.id}/agents/${agentId}/webhook`,
        {
          method: "PUT",
          body: { webhook_url: trimmed, event_types: draftEventTypes },
        }
      );
      setConfig(resp);
      setSecret(resp.signing_secret);
      setEditing(false);
      setDraftUrl("");
      setDraftEventTypes(resp.default_event_types);
      if (!resp.signing_secret) {
        setInfo("Webhook updated.");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleRemoveWebhook() {
    if (!agentId) return;
    setBusy(true);
    setError(null);
    setInfo(null);
    setSecret(null);
    try {
      const resp = await apiFetch<WebhookConfig>(
        `/v1/organizations/${ctx.currentOrg.id}/agents/${agentId}/webhook`,
        { method: "DELETE" }
      );
      setConfig(resp);
      setConfirmRemoveOpen(false);
      setInfo("Webhook removed.");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function handleRotateSecret() {
    if (!agentId) return;
    setBusy(true);
    setError(null);
    setInfo(null);
    setSecret(null);
    try {
      const resp = await apiFetch<WebhookConfig>(
        `/v1/organizations/${ctx.currentOrg.id}/agents/${agentId}/webhook/rotate-secret`,
        { method: "POST" }
      );
      setConfig(resp);
      setSecret(resp.signing_secret);
      setConfirmRotateOpen(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function handleSaveModelBackend() {
    if (!agentId) return;
    setModelBackendSaving(true);
    setModelBackendError(null);
    setInfo(null);
    try {
      const nextBackend =
        draftModelBackend === "direct"
          ? { kind: "direct" as const }
          : {
              kind: "router" as const,
              router_id: draftModelBackend.slice("router:".length),
            };
      const resp = await updateAgentModelBackend(
        ctx.currentOrg.id,
        agentId,
        nextBackend
      );
      setModelBackend(resp);
      setDraftModelBackend(modelBackendValue(resp));
      setInfo(
        "Model backend updated. New sessions will use the new active version."
      );
    } catch (e) {
      setModelBackendError(e instanceof Error ? e.message : String(e));
    } finally {
      setModelBackendSaving(false);
    }
  }

  async function handleConfirmDeleteAgent() {
    if (!agentId) return;
    setDeleting(true);
    setDeleteError(null);
    try {
      await deleteAgent(ctx.currentOrg.id, agentId);
      navigate("/agents");
    } catch (e) {
      setDeleteError(e instanceof Error ? e.message : String(e));
      setDeleting(false);
    }
  }

  const isOn = Boolean(config?.webhook_url);
  const webhookEventOptions = config?.event_type_options ?? [];
  const currentModelBackendValue = modelBackend
    ? modelBackendValue(modelBackend)
    : "direct";
  const modelBackendChanged =
    modelBackend !== null && draftModelBackend !== currentModelBackendValue;
  const modelBackendHelp = modelBackend
    ? modelBackendHelpText(modelBackend, routers, draftModelBackend)
    : null;
  const manifestModelSelectable =
    modelBackend !== null && modelBackend.direct_model !== null;
  const modelBackendOptions = modelBackend
    ? [
        {
          value: "direct",
          label: "Manifest model",
          disabled: !manifestModelSelectable,
        },
        ...(currentRouterMissing(modelBackend, routers) &&
        modelBackend.backend.kind === "router"
          ? [
              {
                value: currentModelBackendValue,
                label: modelBackend.backend.router_id,
              },
            ]
          : []),
        ...(routers ?? []).map((router) => ({
          value: `router:${router.id}`,
          label: router.name,
        })),
      ]
    : [];
  const modelBackendSaveDisabled =
    modelBackendSaving ||
    !draftModelBackend ||
    (draftModelBackend === "direct" && !manifestModelSelectable);
  const modelBackendErrorBanner = modelBackendError ? (
    <div className="mb-4 border border-destructive/50 bg-destructive/10 p-3 text-sm">
      {modelBackendError}
    </div>
  ) : null;

  return (
    <AgentLayout activeTab="settings">
      {error && (
        <StatusBanner
          variant="error"
          message={error}
          onDismiss={() => setError(null)}
        />
      )}
      {info && (
        <StatusBanner
          variant="info"
          message={info}
          onDismiss={() => setInfo(null)}
        />
      )}

      <section>
        <div className="mb-1 flex min-h-8 items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <h2 className="text-base font-medium">Model Routing</h2>
            {modelBackend ? <ModelBackendBadge backend={modelBackend} /> : null}
          </div>
          {canManageModelBackend && modelBackendChanged ? (
            <Button
              type="button"
              size="sm"
              onClick={handleSaveModelBackend}
              disabled={modelBackendSaveDisabled}
            >
              {modelBackendSaving ? "Saving…" : "Save"}
            </Button>
          ) : null}
        </div>
        <p className="mb-4 text-xs text-muted-foreground">
          Choose whether this agent uses the model in its manifest or routes
          through one of your Dari Routers. Saving creates a new active version.
        </p>

        {!canManageModelBackend ? (
          <div className="mb-4 border border-border bg-muted/30 p-3 text-sm text-muted-foreground">
            Only organization owners and admins can configure agent model routing.
          </div>
        ) : modelBackend === null ? (
          modelBackendErrorBanner ?? (
            <div className="text-sm text-muted-foreground">loading…</div>
          )
        ) : (
          <>
            {modelBackendErrorBanner}
            <div className="max-w-xl">
              <DropdownSelect
                value={draftModelBackend}
                onValueChange={setDraftModelBackend}
                options={modelBackendOptions}
                disabled={modelBackendSaving}
                ariaLabel="Model routing"
                className="w-full"
              />
              {modelBackendHelp ? (
                <p className="mt-2 text-xs text-muted-foreground">
                  {modelBackendHelp}
                </p>
              ) : null}
              {routers === null ? (
                <p className="mt-2 text-xs text-muted-foreground">loading routers…</p>
              ) : routers.length === 0 ? (
                <p className="mt-2 text-xs text-muted-foreground">
                  No routers yet. Create one from the Routers page to route this
                  agent's model calls.
                </p>
              ) : null}
            </div>
          </>
        )}
      </section>

      <Separator className="my-5" />

      <section>
        <form
          id="webhook-edit-form"
          onSubmit={handleSubmitUrl}
          className="contents"
        />

        <div className="mb-1 flex min-h-8 items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <h2 className="text-base font-medium">Webhook</h2>
            <StatusBadge on={isOn} />
          </div>
          <div className="flex items-center gap-2">
            {editing ? (
              <>
                <Button
                  type="submit"
                  form="webhook-edit-form"
                  size="sm"
                  disabled={busy || !draftUrl.trim() || draftEventTypes.length === 0}
                >
                  {busy ? "Saving…" : isOn ? "Save" : "Add"}
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={cancelEditing}
                  disabled={busy}
                  className="text-muted-foreground hover:text-foreground"
                >
                  Cancel
                </Button>
              </>
            ) : isOn && config ? (
              <>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => setConfirmRotateOpen(true)}
                  disabled={busy}
                >
                  <RefreshCw className="mr-1.5 h-3 w-3" />
                  Refresh Secret
                </Button>
                <Button
                  type="button"
                  variant="destructive"
                  size="sm"
                  onClick={() => setConfirmRemoveOpen(true)}
                  disabled={busy}
                >
                  <X className="mr-1.5 h-3 w-3" />
                  Remove
                </Button>
              </>
            ) : null}
          </div>
        </div>
        <p className="mb-4 text-xs text-muted-foreground">
          Forwards external tool calls and lifecycle events from this agent to
          your server.
        </p>

        {config && !isOn && !editing ? (
          <Button
            type="button"
            size="sm"
            onClick={startEditing}
            disabled={busy}
            className="flex w-fit"
          >
            <Plus className="mr-1.5 h-3 w-3" />
            Add Webhook
          </Button>
        ) : null}

        {config === null && !error ? (
          <div className="text-sm text-muted-foreground">loading…</div>
        ) : editing ? (
          <div className="space-y-4">
            <div>
              <div className="text-xs uppercase tracking-widest text-muted-foreground">
                Endpoint
              </div>
              <Input
                form="webhook-edit-form"
                value={draftUrl}
                onChange={(e) => setDraftUrl(e.target.value)}
                placeholder="https://example.com/dari/webhook"
                className="mt-1 h-8 px-2 font-mono text-sm"
                autoFocus
                disabled={busy}
              />
            </div>
            <div>
              <div className="text-xs uppercase tracking-widest text-muted-foreground">
                Events
              </div>
              <div className="mt-2 grid gap-2 sm:grid-cols-2">
                {webhookEventOptions.map((option) => {
                  const selected = draftEventTypes.includes(option.value);
                  return (
                    <label
                      key={option.value}
                      className="flex cursor-pointer gap-2 rounded-md border border-border p-3 text-sm"
                    >
                      <Checkbox
                        checked={selected}
                        onChange={() => toggleDraftEventType(option.value)}
                        className="mt-0.5"
                        disabled={busy}
                      />
                      <span>
                        <span className="block text-foreground">{option.label}</span>
                        <span className="block text-xs text-muted-foreground">
                          {option.description}
                        </span>
                      </span>
                    </label>
                  );
                })}
              </div>
              {draftEventTypes.length === 0 ? (
                <p className="mt-2 text-xs text-destructive">
                  Select at least one event type.
                </p>
              ) : null}
            </div>
          </div>
        ) : isOn && config ? (
          <div className="space-y-4">
            <div>
              <div className="text-xs uppercase tracking-widest text-muted-foreground">
                Endpoint
              </div>
              <div className="mt-1 flex flex-wrap items-baseline gap-x-3 gap-y-1">
                <code className="min-w-0 break-all font-mono text-sm text-foreground">
                  {config.webhook_url}
                </code>
                <button
                  type="button"
                  onClick={startEditing}
                  disabled={busy}
                  className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <Pencil className="h-3 w-3" />
                  Edit
                </button>
              </div>
            </div>
            <div>
              <div className="text-xs uppercase tracking-widest text-muted-foreground">
                Events
              </div>
              <div className="mt-1 flex flex-wrap gap-2">
                {webhookEventOptions
                  .filter((option) => config.event_types.includes(option.value))
                  .map((option) => (
                    <span
                      key={option.value}
                      className="rounded-full border border-border px-2 py-0.5 text-xs text-muted-foreground"
                    >
                      {option.label}
                    </span>
                  ))}
              </div>
            </div>
          </div>
        ) : null}
      </section>

      <Separator className="my-5" />

      <section>
        <h2 className="text-base font-medium">Danger Zone</h2>
        <p className="mt-1 text-xs text-muted-foreground">
          Hides the agent and stops new sessions. Cannot be undone.
        </p>
        <Button
          type="button"
          variant="destructive"
          size="sm"
          className="mt-4"
          onClick={() => setConfirmDeleteOpen(true)}
        >
          <Trash2 className="mr-2 h-3.5 w-3.5" />
          Delete Agent
        </Button>
      </section>

      <ConfirmDialog
        open={confirmRemoveOpen}
        onOpenChange={(open) => {
          if (!busy) setConfirmRemoveOpen(open);
        }}
        title="Remove Webhook?"
        description="Dari will stop sending tool-call events to this URL. The signing secret will be cleared."
        confirmLabel="Remove"
        cancelLabel="Cancel"
        variant="destructive"
        confirming={busy}
        onConfirm={handleRemoveWebhook}
      />

      <ConfirmDialog
        open={confirmRotateOpen}
        onOpenChange={(open) => {
          if (!busy) setConfirmRotateOpen(open);
        }}
        title="Refresh Signing Secret?"
        description="The current signing secret will stop working immediately. Your server must be updated with the new secret before it can verify incoming webhooks again."
        confirmLabel="Refresh"
        cancelLabel="Cancel"
        confirming={busy}
        onConfirm={handleRotateSecret}
      />

      <SigningSecretDialog
        secret={secret}
        onClose={() => setSecret(null)}
      />

      <ConfirmDialog
        open={confirmDeleteOpen}
        onOpenChange={(open) => {
          if (!deleting) {
            setConfirmDeleteOpen(open);
            if (!open) setDeleteError(null);
          }
        }}
        title="Delete This Agent?"
        description="This hides the agent from your dashboard and stops its existing sessions from accepting new messages. Published versions are preserved, but no new sessions can be created."
        confirmLabel="Delete"
        cancelLabel="Cancel"
        variant="destructive"
        confirming={deleting}
        onConfirm={handleConfirmDeleteAgent}
        error={deleteError}
      />
    </AgentLayout>
  );
}

function modelBackendValue(config: AgentModelBackendResponse): string {
  return config.backend.kind === "router"
    ? `router:${config.backend.router_id}`
    : "direct";
}

function directModelLabel(config: AgentModelBackendResponse): string {
  if (!config.direct_model) return "not configured in manifest";
  const provider = config.direct_model.provider
    ? `${config.direct_model.provider}/`
    : "";
  return `${provider}${config.direct_model.model}`;
}

function modelBackendHelpText(
  config: AgentModelBackendResponse,
  routers: ModelRouter[] | null,
  value: string
): string | null {
  if (value === "direct") {
    return config.direct_model
      ? `Uses the manifest model ${directModelLabel(config)}.`
      : "This manifest defines no llm block, so manifest-model routing is unavailable.";
  }

  if (!value.startsWith("router:")) return null;

  const routerId = value.slice("router:".length);
  const router = routers?.find((candidate) => candidate.id === routerId);
  if (router) {
    return `${router.id} · ${router.enabled_models.length} models`;
  }
  return routers === null
    ? `Loading router ${routerId}…`
    : `Router ${routerId} is not visible in this org.`;
}

function currentRouterMissing(
  config: AgentModelBackendResponse,
  routers: ModelRouter[] | null
): boolean {
  if (config.backend.kind !== "router") return false;
  if (routers === null) return true;
  return !routers.some((router) => router.id === config.backend.router_id);
}

function ModelBackendBadge({
  backend,
}: {
  backend: AgentModelBackendResponse;
}) {
  return (
    <span className="inline-flex items-center gap-1.5 border border-border px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-widest text-muted-foreground">
      {backend.backend.kind === "router" ? "Router" : "Manifest model"}
    </span>
  );
}

function SigningSecretDialog({
  secret,
  onClose,
}: {
  secret: string | null;
  onClose: () => void;
}) {
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!secret) setCopied(false);
  }, [secret]);

  async function handleCopy() {
    if (!secret) return;
    try {
      await navigator.clipboard.writeText(secret);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      // ignore — user can still select and copy manually
    }
  }

  return (
    <DialogPrimitive.Root
      open={Boolean(secret)}
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
    >
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay
          className={cn(
            "fixed inset-0 z-50 bg-black/70 backdrop-blur-sm",
            "data-[state=open]:animate-in data-[state=closed]:animate-out",
            "data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0"
          )}
        />
        <DialogPrimitive.Content
          className={cn(
            "fixed left-1/2 top-1/2 z-50 w-full max-w-md -translate-x-1/2 -translate-y-1/2",
            "border border-border bg-card p-6 shadow-lg",
            "focus:outline-none",
            "data-[state=open]:animate-in data-[state=closed]:animate-out",
            "data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0",
            "data-[state=closed]:zoom-out-95 data-[state=open]:zoom-in-95"
          )}
        >
          <DialogPrimitive.Title className="text-base font-medium text-foreground">
            New Signing Secret
          </DialogPrimitive.Title>
          <DialogPrimitive.Description className="mt-2 text-sm text-muted-foreground">
            Copy this now. It will not be shown again.
          </DialogPrimitive.Description>

          <div className="mt-5 flex items-stretch gap-2">
            <code className="min-w-0 flex-1 overflow-x-auto whitespace-pre border border-border bg-muted/40 px-3 py-2 font-mono text-xs text-foreground">
              {secret ?? ""}
            </code>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={handleCopy}
              className="shrink-0"
            >
              {copied ? (
                <>
                  <Check className="mr-1.5 h-3 w-3 text-brand" />
                  Copied
                </>
              ) : (
                <>
                  <Copy className="mr-1.5 h-3 w-3" />
                  Copy
                </>
              )}
            </Button>
          </div>

          <div className="mt-6 flex justify-end">
            <Button type="button" size="sm" onClick={onClose}>
              Done
            </Button>
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

function StatusBanner({
  variant,
  message,
  onDismiss,
}: {
  variant: "error" | "info";
  message: string;
  onDismiss: () => void;
}) {
  return (
    <div
      className={cn(
        "mb-6 flex items-center gap-3 border p-3 text-sm",
        variant === "error"
          ? "border-destructive/50 bg-destructive/10"
          : "border-border bg-muted/40"
      )}
    >
      <span className="min-w-0 flex-1 break-words">{message}</span>
      <button
        type="button"
        onClick={onDismiss}
        aria-label="Dismiss"
        className="inline-flex h-5 w-5 shrink-0 items-center justify-center text-muted-foreground hover:text-foreground"
      >
        <X className="h-3.5 w-3.5" />
      </button>
    </div>
  );
}

function StatusBadge({ on }: { on: boolean }) {
  return (
    <span className="inline-flex items-center gap-1.5 border border-border px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-widest text-muted-foreground">
      <span
        className={cn(
          "inline-block h-1.5 w-1.5",
          on ? "bg-brand" : "bg-muted-foreground"
        )}
      />
      {on ? "On" : "Off"}
    </span>
  );
}
