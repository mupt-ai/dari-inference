import { useEffect, useState, type FormEvent } from "react";
import { useOutletContext } from "react-router-dom";
import { Check, Copy, MoreVertical, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import {
  createApiKey,
  listApiKeys,
  revokeApiKey,
  type IssuedOrganizationApiKey,
  type OrganizationApiKey,
} from "@/lib/auth";
import type { AppContext } from "@/routes/AppLayout";

export default function ApiKeys() {
  const ctx = useOutletContext<AppContext>();
  const [keys, setKeys] = useState<OrganizationApiKey[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [label, setLabel] = useState("");
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [issued, setIssued] = useState<IssuedOrganizationApiKey | null>(null);
  const [copied, setCopied] = useState(false);

  const [pendingRevoke, setPendingRevoke] =
    useState<OrganizationApiKey | null>(null);
  const [revoking, setRevoking] = useState(false);
  const [revokeError, setRevokeError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    listApiKeys(ctx.currentOrg.id)
      .then((items) => {
        if (!cancelled) setKeys(items);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentOrg.id]);

  const visibleKeys = keys?.filter(
    (k) => k.key_kind === "manual" && k.revoked_at === null
  );

  const handleCreate = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const trimmed = label.trim();
    if (!trimmed) return;
    setCreating(true);
    setCreateError(null);
    try {
      const result = await createApiKey(ctx.currentOrg.id, trimmed);
      setIssued(result);
      setKeys((prev) => (prev ? [result, ...prev] : [result]));
      setLabel("");
    } catch (err) {
      setCreateError(err instanceof Error ? err.message : String(err));
    } finally {
      setCreating(false);
    }
  };

  const handleCopy = async () => {
    if (!issued) return;
    await navigator.clipboard.writeText(issued.api_key);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const handleConfirmRevoke = async () => {
    if (!pendingRevoke) return;
    const target = pendingRevoke;
    setRevoking(true);
    setRevokeError(null);
    try {
      await revokeApiKey(ctx.currentOrg.id, target.id);
      setKeys((prev) =>
        prev ? prev.filter((k) => k.id !== target.id) : prev
      );
      setPendingRevoke(null);
    } catch (err) {
      setRevokeError(err instanceof Error ? err.message : String(err));
    } finally {
      setRevoking(false);
    }
  };

  const handleRevokeDialogOpenChange = (open: boolean) => {
    if (!open && !revoking) {
      setPendingRevoke(null);
      setRevokeError(null);
    }
  };

  return (
    <div className="px-6 py-6">
      <div className="mb-6">
        <h1 className="text-xl font-medium">API Keys</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Programmatic access to {ctx.currentOrg.name}.
        </p>
      </div>

      {error && (
        <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {error}
        </div>
      )}

      <Card className="mb-6">
        <CardHeader>
          <CardTitle>Create API key</CardTitle>
          <CardDescription>
            Issue a new key for scripts, CI, or other programmatic clients.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleCreate} className="flex items-start gap-2">
            <Input
              value={label}
              onChange={(e) => setLabel(e.target.value)}
              placeholder="Label (e.g. production CI)"
              disabled={creating}
              maxLength={255}
              className="max-w-sm"
            />
            <Button type="submit" disabled={creating || !label.trim()}>
              {creating ? "Creating…" : "Create key"}
            </Button>
          </form>
          {createError && (
            <p className="mt-2 text-xs text-destructive-foreground">
              {createError}
            </p>
          )}
        </CardContent>
      </Card>

      {issued && (
        <Card className="mb-6 border-brand/60">
          <CardHeader className="flex flex-row items-start justify-between gap-2 space-y-0">
            <div className="flex flex-col gap-1.5">
              <CardTitle>Copy your key now</CardTitle>
              <CardDescription>
                This is the only time the full key will be shown. Store it
                somewhere safe — you won't be able to retrieve it again.
              </CardDescription>
            </div>
            <button
              type="button"
              aria-label="Dismiss"
              onClick={() => {
                setIssued(null);
                setCopied(false);
              }}
              className="-mr-1 -mt-1 inline-flex h-7 w-7 shrink-0 items-center justify-center text-muted-foreground hover:bg-accent hover:text-foreground"
            >
              <X className="h-4 w-4" />
            </button>
          </CardHeader>
          <CardContent>
            <button
              type="button"
              onClick={handleCopy}
              className="group flex w-full items-center gap-3 rounded-md border border-border bg-muted/40 p-3 text-left transition-colors hover:border-brand-dark hover:bg-muted/60"
            >
              <code className="flex-1 break-all text-xs text-foreground">
                {issued.api_key}
              </code>
              <span className="shrink-0 text-muted-foreground group-hover:text-foreground">
                {copied ? (
                  <Check className="h-4 w-4 text-brand" />
                ) : (
                  <Copy className="h-4 w-4" />
                )}
              </span>
            </button>
          </CardContent>
        </Card>
      )}

      <ConfirmDialog
        open={pendingRevoke !== null}
        onOpenChange={handleRevokeDialogOpenChange}
        title={
          pendingRevoke
            ? `Revoke API key "${pendingRevoke.label}"?`
            : "Revoke API key?"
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
        <div className="text-sm text-muted-foreground">loading…</div>
      ) : visibleKeys && visibleKeys.length === 0 ? (
        <div className="text-sm text-muted-foreground">
          No API keys yet. Create one above to get started.
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          {visibleKeys?.map((key) => (
            <Card key={key.id}>
              <CardHeader className="flex flex-row items-start justify-between gap-2 space-y-0">
                <div className="flex flex-col gap-1.5">
                  <CardTitle>{key.label}</CardTitle>
                  <CardDescription>
                    created {formatDate(key.created_at)}
                  </CardDescription>
                </div>
                <DropdownMenu>
                  <DropdownMenuTrigger
                    aria-label="API key actions"
                    className="-mr-1 -mt-1 inline-flex h-7 w-7 shrink-0 items-center justify-center text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                  >
                    <MoreVertical className="h-4 w-4" />
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end">
                    <DropdownMenuItem
                      onSelect={() => setPendingRevoke(key)}
                      className="text-destructive-foreground focus:bg-destructive/10 focus:text-destructive-foreground"
                    >
                      Revoke
                    </DropdownMenuItem>
                  </DropdownMenuContent>
                </DropdownMenu>
              </CardHeader>
              <CardContent className="flex flex-col gap-1 text-xs text-muted-foreground">
                <div>
                  <span className="uppercase tracking-widest">prefix</span>{" "}
                  <code className="text-foreground">{key.key_prefix}…</code>
                </div>
                <div>
                  <span className="uppercase tracking-widest">last used</span>{" "}
                  <span className="text-foreground">
                    {key.last_used_at ? formatDate(key.last_used_at) : "never"}
                  </span>
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      <p className="mt-8 text-xs text-muted-foreground">
        Keys created by <code>dari auth login</code> are managed automatically
        and don't appear here.
      </p>
    </div>
  );
}

function formatDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}
