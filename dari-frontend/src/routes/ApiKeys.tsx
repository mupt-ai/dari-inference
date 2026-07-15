import { useEffect, useRef, useState, type FormEvent } from "react";
import { useOutletContext } from "react-router-dom";
import { Ban, Check, Copy, MoreVertical, Plus, UserRoundPlus, X } from "lucide-react";
import * as DialogPrimitive from "@radix-ui/react-dialog";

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
  listOrganizationMembers,
  revokeApiKey,
  setApiKeyAttribution,
  type CreatableOrganizationApiKeyType,
  type IssuedOrganizationApiKey,
  type OrganizationApiKey,
  type OrganizationApiKeyType,
  type OrganizationMember,
} from "@/lib/auth";
import { copyTextToClipboard, errorMessage, formatDate } from "@/lib/utils";
import { ApiKeyAttributionDialog } from "@/routes/ApiKeyAttributionDialog";
import type { AppContext } from "@/routes/AppLayout";

const API_KEY_TYPES: Array<{
  value: CreatableOrganizationApiKeyType;
  label: string;
  description: string;
}> = [
  {
    value: "management",
    label: "Management",
    description: "Use for Dari API and CLI management.",
  },
  {
    value: "routing",
    label: "Routing",
    description: "Use only for router traffic.",
  },
];

type MemberLoadState =
  | { status: "loading" }
  | { status: "ready"; members: OrganizationMember[] }
  | { status: "failed" };

export default function ApiKeys() {
  const ctx = useOutletContext<AppContext>();
  const [keys, setKeys] = useState<OrganizationApiKey[] | null>(null);
  const [memberLoadState, setMemberLoadState] = useState<MemberLoadState>({
    status: "loading",
  });
  const [error, setError] = useState<string | null>(null);

  const [showCreateForm, setShowCreateForm] = useState(false);
  const [label, setLabel] = useState("");
  const [keyType, setKeyType] = useState<CreatableOrganizationApiKeyType>("management");
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [issued, setIssued] = useState<IssuedOrganizationApiKey | null>(null);
  const [copied, setCopied] = useState(false);
  const [copyError, setCopyError] = useState<string | null>(null);

  const [pendingRevoke, setPendingRevoke] = useState<OrganizationApiKey | null>(null);
  const [revoking, setRevoking] = useState(false);
  const [revokeError, setRevokeError] = useState<string | null>(null);

  const [attributionKey, setAttributionKey] = useState<OrganizationApiKey | null>(null);
  const [attributing, setAttributing] = useState(false);
  const [attributionError, setAttributionError] = useState<string | null>(null);
  const attributionOperationRef = useRef(0);

  useEffect(() => {
    let cancelled = false;
    attributionOperationRef.current += 1;
    setKeys(null);
    setMemberLoadState({ status: "loading" });
    setError(null);
    setAttributionKey(null);
    setAttributing(false);
    setAttributionError(null);
    listApiKeys(ctx.currentOrg.id)
      .then((keyItems) => {
        if (!cancelled) setKeys(keyItems);
      })
      .catch((e) => {
        if (!cancelled) setError(errorMessage(e));
      });
    listOrganizationMembers(ctx.currentOrg.id)
      .then((memberItems) => {
        if (!cancelled) {
          setMemberLoadState({ status: "ready", members: memberItems });
        }
      })
      .catch(() => {
        if (!cancelled) setMemberLoadState({ status: "failed" });
      });
    return () => {
      cancelled = true;
      attributionOperationRef.current += 1;
    };
  }, [ctx.currentOrg.id]);

  const visibleKeys = keys?.filter(
    (key) => key.key_kind === "manual" && key.revoked_at === null
  );

  const handleCreate = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const trimmed = label.trim();
    if (!trimmed) return;
    setCreating(true);
    setCreateError(null);
    try {
      const result = await createApiKey(ctx.currentOrg.id, trimmed, keyType);
      setIssued(result);
      setKeys((prev) => (prev ? [result, ...prev] : [result]));
      setLabel("");
      setKeyType("management");
      setShowCreateForm(false);
    } catch (err) {
      setCreateError(errorMessage(err));
    } finally {
      setCreating(false);
    }
  };

  const handleCancelCreate = () => {
    if (creating) return;
    setShowCreateForm(false);
    setLabel("");
    setKeyType("management");
    setCreateError(null);
  };

  const handleCopy = async () => {
    if (!issued) return;
    const didCopy = await copyTextToClipboard(issued.api_key);
    if (!didCopy) {
      setCopied(false);
      setCopyError("Copy failed. Select the key and copy it manually.");
      return;
    }
    setCopyError(null);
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
      setKeys((prev) => prev?.filter((key) => key.id !== target.id) ?? prev);
      setPendingRevoke(null);
    } catch (err) {
      setRevokeError(errorMessage(err));
    } finally {
      setRevoking(false);
    }
  };

  const handleSaveAttribution = async (userId: string | null) => {
    if (!attributionKey) return;
    const operation = ++attributionOperationRef.current;
    setAttributing(true);
    setAttributionError(null);
    try {
      const updated = await setApiKeyAttribution(
        ctx.currentOrg.id,
        attributionKey.id,
        userId
      );
      if (operation !== attributionOperationRef.current) return;
      setKeys((previous) =>
        previous?.map((key) => (key.id === updated.id ? updated : key)) ?? previous
      );
      setAttributionKey(null);
    } catch (err) {
      if (operation === attributionOperationRef.current) {
        setAttributionError(errorMessage(err));
      }
    } finally {
      if (operation === attributionOperationRef.current) {
        setAttributing(false);
      }
    }
  };

  return (
    <div className="px-6 py-6">
      <div className="mb-6 flex items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-medium">API Keys</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Programmatic access to {ctx.currentOrg.name}.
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

      {error && <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm">{error}</div>}

      <CreateKeyDialog
        open={showCreateForm}
        onOpenChange={(open) => (open ? setShowCreateForm(true) : handleCancelCreate())}
        label={label}
        keyType={keyType}
        onLabelChange={setLabel}
        onKeyTypeChange={setKeyType}
        creating={creating}
        createError={createError}
        onSubmit={handleCreate}
      />

      {issued && (
        <Card className="mb-6 border-brand/60">
          <CardHeader className="flex flex-row items-start justify-between gap-2 space-y-0">
            <div className="flex flex-col gap-1.5">
              <CardTitle>Copy Your Key Now</CardTitle>
              <CardDescription>
                This is the only time the full key will be shown. Store it somewhere safe — you won't be able to retrieve it again.
              </CardDescription>
            </div>
            <button
              type="button"
              aria-label="Dismiss"
              onClick={() => {
                setIssued(null);
                setCopied(false);
                setCopyError(null);
              }}
              className="-mr-1 -mt-1 inline-flex h-7 w-7 shrink-0 items-center justify-center text-muted-foreground hover:bg-accent hover:text-foreground"
            >
              <X className="h-4 w-4" />
            </button>
          </CardHeader>
          <CardContent>
            <div className="flex flex-col gap-2">
              <div className="flex items-stretch gap-2">
                <div
                  role="textbox"
                  aria-label="New API Key"
                  tabIndex={0}
                  className="min-w-0 flex-1 select-all rounded-md border border-border bg-card px-3 py-2 font-mono text-xs text-foreground outline-none focus-visible:ring-1 focus-visible:ring-ring"
                >
                  <code className="break-all">{issued.api_key}</code>
                </div>
                <Button type="button" variant="outline" size="sm" onClick={handleCopy} className="h-auto shrink-0">
                  {copied ? <Check className="mr-1.5 h-3 w-3 text-brand" /> : <Copy className="mr-1.5 h-3 w-3" />}
                  {copied ? "Copied" : "Copy"}
                </Button>
              </div>
              {copyError && <p className="text-xs text-muted-foreground">{copyError}</p>}
            </div>
          </CardContent>
        </Card>
      )}

      <ConfirmDialog
        open={pendingRevoke !== null}
        onOpenChange={(open) => {
          if (!open && !revoking) {
            setPendingRevoke(null);
            setRevokeError(null);
          }
        }}
        title={pendingRevoke ? `Revoke API Key "${pendingRevoke.label}"?` : "Revoke API Key?"}
        description="Any client using this key will immediately fail to authenticate. This cannot be undone."
        confirmLabel="Revoke"
        cancelLabel="Cancel"
        variant="destructive"
        confirming={revoking}
        onConfirm={handleConfirmRevoke}
        error={revokeError}
      />

      {attributionKey && memberLoadState.status === "ready" && (
        <ApiKeyAttributionDialog
          apiKey={attributionKey}
          members={memberLoadState.members}
          saving={attributing}
          error={attributionError}
          onOpenChange={(open) => {
            if (!open && !attributing) {
              setAttributionKey(null);
              setAttributionError(null);
            }
          }}
          onSave={handleSaveAttribution}
        />
      )}

      {keys === null && !error ? (
        <div className="text-sm text-muted-foreground">Loading…</div>
      ) : visibleKeys && visibleKeys.length === 0 ? (
        <div className="text-sm text-muted-foreground">No API Keys Yet. Use Create Key To Get Started.</div>
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          {visibleKeys?.map((key) => (
            <Card key={key.id}>
              <CardHeader className="flex flex-row items-start justify-between gap-2 space-y-0">
                <div className="flex flex-col gap-1.5">
                  <CardTitle>{key.label}</CardTitle>
                  <CardDescription>Created {formatDate(key.created_at)}</CardDescription>
                </div>
                <DropdownMenu>
                  <DropdownMenuTrigger aria-label="API Key Actions" className="-mr-1 -mt-1 inline-flex h-7 w-7 shrink-0 items-center justify-center text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring">
                    <MoreVertical className="h-4 w-4" />
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end">
                    <DropdownMenuItem
                      disabled={memberLoadState.status !== "ready"}
                      onSelect={() => {
                        setAttributionError(null);
                        setAttributionKey(key);
                      }}
                    >
                      <UserRoundPlus className="size-4" aria-hidden="true" />
                      Assign To Teammate
                    </DropdownMenuItem>
                    <DropdownMenuItem
                      onSelect={() => setPendingRevoke(key)}
                      className="focus:bg-destructive/10"
                    >
                      <Ban className="size-4 text-destructive" aria-hidden="true" />
                      Revoke
                    </DropdownMenuItem>
                  </DropdownMenuContent>
                </DropdownMenu>
              </CardHeader>
              <CardContent className="flex flex-col gap-1 text-xs text-muted-foreground">
                <div><span className="uppercase">Prefix</span> <code className="text-foreground">{key.key_prefix}…</code></div>
                <div><span className="uppercase">Type</span> <span className="text-foreground">{formatApiKeyType(key.key_type)}</span></div>
                <div>
                  <span className="uppercase">Assigned To</span>{" "}
                  <span className="text-foreground">
                    {formatAttribution(key, memberLoadState)}
                  </span>
                </div>
                <div><span className="uppercase">Last Used</span> <span className="text-foreground">{key.last_used_at ? formatDate(key.last_used_at) : "Never"}</span></div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}

function CreateKeyDialog({
  open,
  onOpenChange,
  label,
  keyType,
  onLabelChange,
  onKeyTypeChange,
  creating,
  createError,
  onSubmit,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  label: string;
  keyType: CreatableOrganizationApiKeyType;
  onLabelChange: (value: string) => void;
  onKeyTypeChange: (value: CreatableOrganizationApiKeyType) => void;
  creating: boolean;
  createError: string | null;
  onSubmit: (event: FormEvent<HTMLFormElement>) => void;
}) {
  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-black/70" />
        <DialogPrimitive.Content className="fixed left-1/2 top-1/2 z-50 w-[calc(100vw-2rem)] max-w-md -translate-x-1/2 -translate-y-1/2 border border-border bg-card p-6 shadow-lg focus:outline-none">
          <div className="mb-5 flex items-start justify-between gap-4">
            <div>
              <DialogPrimitive.Title className="text-base font-medium text-foreground">Create API Key</DialogPrimitive.Title>
            </div>
            <button type="button" aria-label="Close" onClick={() => onOpenChange(false)} disabled={creating} className="-mr-2 -mt-2 inline-flex h-8 w-8 shrink-0 items-center justify-center text-muted-foreground hover:bg-accent hover:text-foreground disabled:pointer-events-none disabled:opacity-50">
              <X className="h-4 w-4" />
            </button>
          </div>

          <form onSubmit={onSubmit} className="space-y-4">
            <div className="space-y-2">
              <label htmlFor="api-key-label" className="text-sm font-medium">Label</label>
              <Input id="api-key-label" value={label} onChange={(event) => onLabelChange(event.target.value)} placeholder="e.g. Production CI" disabled={creating} maxLength={255} autoFocus />
            </div>

            <div className="space-y-2">
              <div className="text-sm font-medium">Key Type</div>
              <div className="space-y-2">
                {API_KEY_TYPES.map((option) => {
                  const selected = keyType === option.value;
                  return (
                    <label
                      key={option.value}
                      className={`grid cursor-pointer grid-cols-[1rem_1fr] items-center gap-3 border p-3 transition-colors ${
                        selected ? "border-foreground bg-accent/30" : "border-border"
                      } ${creating ? "cursor-not-allowed opacity-60" : ""}`}
                    >
                      <span className="relative inline-flex h-4 w-4 shrink-0">
                        <input
                          type="radio"
                          name="api-key-type"
                          value={option.value}
                          checked={selected}
                          onChange={() => onKeyTypeChange(option.value)}
                          disabled={creating}
                          className="peer absolute inset-0 h-4 w-4 cursor-pointer opacity-0 disabled:cursor-not-allowed"
                        />
                        <span className="pointer-events-none flex h-4 w-4 items-center justify-center rounded-full border border-border bg-background transition-colors peer-checked:border-neutral-500 peer-checked:bg-neutral-950 peer-checked:[&>span]:opacity-100 peer-focus-visible:outline-none peer-focus-visible:ring-1 peer-focus-visible:ring-ring">
                          <span className="h-1.5 w-1.5 rounded-full bg-white opacity-0 transition-opacity" />
                        </span>
                      </span>
                      <span className="flex min-w-0 flex-col justify-center gap-1">
                        <span className="block text-sm leading-5 text-foreground">{option.label}</span>
                        <span className="block text-xs leading-5 text-muted-foreground">{option.description}</span>
                      </span>
                    </label>
                  );
                })}
              </div>
            </div>

            {createError && <p className="text-xs text-destructive-foreground">{createError}</p>}
            <p className="text-xs leading-5 text-muted-foreground">The full key will only be shown once after creation.</p>

            <div className="flex justify-end gap-2 pt-1">
              <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={creating}>Cancel</Button>
              <Button type="submit" disabled={creating || !label.trim()}>{creating ? "Creating…" : "Create Key"}</Button>
            </div>
          </form>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

function formatApiKeyType(keyType: OrganizationApiKeyType): string {
  switch (keyType) {
    case "management":
      return "Management";
    case "routing":
      return "Routing";
  }
}

function formatAttribution(
  key: OrganizationApiKey,
  memberLoadState: MemberLoadState
): string {
  if (!key.attributed_to_user_id) return "—";
  if (memberLoadState.status === "loading") return "Loading…";
  if (memberLoadState.status === "failed") return "Unavailable";

  const member = memberLoadState.members.find(
    (candidate) => candidate.user_id === key.attributed_to_user_id
  );
  return member?.display_name?.trim() || member?.email || key.attributed_to_user_id;
}
