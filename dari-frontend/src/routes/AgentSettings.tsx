import { FormEvent, useEffect, useState } from "react";
import { useNavigate, useOutletContext, useParams } from "react-router-dom";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { Check, Copy, Pencil, Plus, RefreshCw, Trash2, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import { apiFetch } from "@/lib/api";
import { deleteAgent } from "@/lib/auth";
import { cn } from "@/lib/utils";
import { AgentLayout } from "@/routes/AgentLayout";
import type { AppContext } from "@/routes/AppLayout";

type WebhookEventType =
  | "tool.call_requested"
  | "session.completed"
  | "session.failed"
  | "batch.completed"
  | "batch.failed"
  | "batch.partial_failed";

type WebhookConfig = {
  webhook_url: string | null;
  signing_enabled: boolean;
  event_types: WebhookEventType[];
  signing_secret: string | null;
};

const DEFAULT_WEBHOOK_EVENT_TYPES: WebhookEventType[] = ["tool.call_requested"];

const WEBHOOK_EVENT_OPTIONS: Array<{
  value: WebhookEventType;
  label: string;
  description: string;
}> = [
  {
    value: "tool.call_requested",
    label: "External tool requests",
    description: "Receive tool calls that your server must answer.",
  },
  {
    value: "session.completed",
    label: "Session completed",
    description: "Receive a notification when a session completes.",
  },
  {
    value: "session.failed",
    label: "Session failed",
    description: "Receive a notification when a session fails.",
  },
  {
    value: "batch.completed",
    label: "Batch completed",
    description: "Receive a notification when every session in a batch completes.",
  },
  {
    value: "batch.failed",
    label: "Batch failed",
    description: "Receive a notification when every session in a batch fails.",
  },
  {
    value: "batch.partial_failed",
    label: "Batch partially failed",
    description: "Receive a notification when a batch has mixed outcomes.",
  },
];

export default function AgentSettings() {
  const ctx = useOutletContext<AppContext>();
  const navigate = useNavigate();
  const { agentId } = useParams<{ agentId: string }>();
  const [config, setConfig] = useState<WebhookConfig | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [secret, setSecret] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(false);
  const [draftUrl, setDraftUrl] = useState("");
  const [draftEventTypes, setDraftEventTypes] = useState<WebhookEventType[]>(
    DEFAULT_WEBHOOK_EVENT_TYPES
  );
  const [confirmRemoveOpen, setConfirmRemoveOpen] = useState(false);
  const [confirmRotateOpen, setConfirmRotateOpen] = useState(false);
  const [confirmDeleteOpen, setConfirmDeleteOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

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

  function startEditing() {
    setDraftUrl(config?.webhook_url ?? "");
    setDraftEventTypes(
      config?.event_types.length
        ? config.event_types
        : DEFAULT_WEBHOOK_EVENT_TYPES
    );
    setError(null);
    setInfo(null);
    setSecret(null);
    setEditing(true);
  }

  function cancelEditing() {
    setEditing(false);
    setDraftUrl("");
    setDraftEventTypes(DEFAULT_WEBHOOK_EVENT_TYPES);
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
      setDraftEventTypes(DEFAULT_WEBHOOK_EVENT_TYPES);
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
                {WEBHOOK_EVENT_OPTIONS.map((option) => {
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
                {WEBHOOK_EVENT_OPTIONS.filter((option) =>
                  config.event_types.includes(option.value)
                ).map((option) => (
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
          Delete agent
        </Button>
      </section>

      <ConfirmDialog
        open={confirmRemoveOpen}
        onOpenChange={(open) => {
          if (!busy) setConfirmRemoveOpen(open);
        }}
        title="Remove webhook?"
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
        title="Refresh signing secret?"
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
        title="Delete this agent?"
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
            New signing secret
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
