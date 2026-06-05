import { type FormEvent, useState } from "react";
import type { Session } from "@supabase/supabase-js";
import { Plus } from "lucide-react";
import { useOutletContext } from "react-router-dom";

import ApiKeyGrid from "@/components/api-keys/ApiKeyGrid";
import CreateKeyDialog from "@/components/api-keys/CreateKeyDialog";
import IssuedKeyCard from "@/components/api-keys/IssuedKeyCard";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { useRoutingApiKeys } from "@/hooks/use-routing-api-keys";
import { ROUTING_API_KEY_LABEL_MAX_LENGTH } from "@/lib/api-key-limits";
import type { IssuedRoutingApiKey, RoutingApiKey } from "@/lib/auth";
import { personalAccountName } from "@/lib/user";

type DashboardContext = {
  session: Session;
};

export default function Home() {
  const { session } = useOutletContext<DashboardContext>();
  const { keys, error, createKey, revokeKey } = useRoutingApiKeys();
  const [showCreateForm, setShowCreateForm] = useState(false);
  const [label, setLabel] = useState("");
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [issued, setIssued] = useState<IssuedRoutingApiKey | null>(null);
  const [pendingRevoke, setPendingRevoke] = useState<RoutingApiKey | null>(null);
  const [revoking, setRevoking] = useState(false);
  const [revokeError, setRevokeError] = useState<string | null>(null);

  const activeKeys = keys?.filter((key) => key.revoked_at === null) ?? [];

  const handleCreate = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmed = label.trim();
    if (!trimmed) return;
    if (trimmed.length > ROUTING_API_KEY_LABEL_MAX_LENGTH) {
      setCreateError(
        `Label must be ${ROUTING_API_KEY_LABEL_MAX_LENGTH} characters or fewer.`
      );
      return;
    }
    setCreating(true);
    setCreateError(null);
    try {
      const result = await createKey(trimmed);
      setIssued(result);
      setLabel("");
      setShowCreateForm(false);
    } catch (caught) {
      setCreateError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setCreating(false);
    }
  };

  const handleConfirmRevoke = async () => {
    if (!pendingRevoke) return;
    setRevoking(true);
    setRevokeError(null);
    try {
      const revoked = await revokeKey(pendingRevoke.id);
      if (issued?.id === revoked.id) setIssued(null);
      setPendingRevoke(null);
    } catch (caught) {
      setRevokeError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setRevoking(false);
    }
  };

  return (
    <div className="px-6 py-6">
      <div className="mb-6 flex items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-medium">API Keys</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Programmatic access to {personalAccountName(session)}.
          </p>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => setShowCreateForm(true)}
          className="shrink-0 bg-white text-black hover:bg-white/90"
        >
          <Plus className="mr-1 h-4 w-4" />
          Create Key
        </Button>
      </div>

      {error ? (
        <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {error}
        </div>
      ) : null}

      <CreateKeyDialog
        open={showCreateForm}
        onOpenChange={(open) => {
          setShowCreateForm(open);
          if (!open) {
            setLabel("");
            setCreateError(null);
          }
        }}
        label={label}
        onLabelChange={setLabel}
        creating={creating}
        createError={createError}
        onSubmit={handleCreate}
      />

      {issued ? (
        <IssuedKeyCard issued={issued} onDismiss={() => setIssued(null)} />
      ) : null}

      <ConfirmDialog
        open={pendingRevoke !== null}
        onOpenChange={(open) => {
          if (!open && !revoking) {
            setPendingRevoke(null);
            setRevokeError(null);
          }
        }}
        title={
          pendingRevoke
            ? `Revoke API Key "${pendingRevoke.label}"?`
            : "Revoke API Key?"
        }
        description="Any client using this key will immediately fail to authenticate. This cannot be undone."
        confirmLabel="Revoke"
        cancelLabel="Cancel"
        variant="destructive"
        confirming={revoking}
        onConfirm={handleConfirmRevoke}
        error={revokeError}
      />

      {keys === null && !error ? (
        <div className="text-sm text-muted-foreground">loading...</div>
      ) : activeKeys.length === 0 ? (
        <div className="text-sm text-muted-foreground">
          No API keys yet. Use Create Key to get started.
        </div>
      ) : (
        <ApiKeyGrid keys={activeKeys} onRevoke={setPendingRevoke} />
      )}
    </div>
  );
}
