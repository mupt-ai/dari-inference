import {
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from "react";
import { useOutletContext } from "react-router-dom";
import { Pencil, Trash2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Input } from "@/components/ui/input";
import {
  deleteCredential,
  listCredentials,
  upsertCredential,
  type OrganizationCredential,
} from "@/lib/auth";
import {
  normalizedCredentialName,
  validateCredentialName,
} from "@/lib/credentials";
import { formatDateTime } from "@/lib/utils";
import type { AppContext } from "@/routes/AppLayout";

export default function Credentials() {
  const ctx = useOutletContext<AppContext>();
  const canManage =
    ctx.currentOrg.role === "owner" || ctx.currentOrg.role === "admin";
  const [credentials, setCredentials] =
    useState<OrganizationCredential[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [value, setValue] = useState("");
  const [editingName, setEditingName] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [pendingRemove, setPendingRemove] =
    useState<OrganizationCredential | null>(null);
  const [removing, setRemoving] = useState(false);
  const [removeError, setRemoveError] = useState<string | null>(null);
  const currentOrgIdRef = useRef(ctx.currentOrg.id);

  useLayoutEffect(() => {
    currentOrgIdRef.current = ctx.currentOrg.id;
  }, [ctx.currentOrg.id]);

  useEffect(() => {
    if (!canManage) {
      setCredentials([]);
      setLoadError(null);
      return;
    }
    let cancelled = false;
    setCredentials(null);
    setLoadError(null);
    listCredentials(ctx.currentOrg.id)
      .then((items) => {
        if (!cancelled) setCredentials(items);
      })
      .catch((e) => {
        if (!cancelled) {
          setLoadError(e instanceof Error ? e.message : String(e));
        }
      });
    return () => {
      cancelled = true;
    };
  }, [canManage, ctx.currentOrg.id]);

  useEffect(() => {
    resetForm();
    setInfo(null);
    setFormError(null);
    setPendingRemove(null);
    setRemoveError(null);
    setSaving(false);
    setRemoving(false);
  }, [ctx.currentOrg.id]);

  const visibleCredentials = useMemo(
    () => [...(credentials ?? [])].sort(compareCredentialNames),
    [credentials]
  );

  function resetForm() {
    setName("");
    setValue("");
    setEditingName(null);
  }

  function startUpdate(credential: OrganizationCredential) {
    setName(credential.name);
    setValue("");
    setEditingName(credential.name);
    setFormError(null);
    setInfo(null);
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canManage) return;
    const normalizedName = normalizedCredentialName(name);
    const nameError = validateCredentialName(normalizedName);
    if (nameError) {
      setFormError(nameError);
      return;
    }
    if (value.length === 0) {
      setFormError("Credential value must be non-empty.");
      return;
    }

    const orgId = ctx.currentOrg.id;
    setSaving(true);
    setFormError(null);
    setInfo(null);
    try {
      const saved = await upsertCredential(orgId, normalizedName, value);
      if (currentOrgIdRef.current !== orgId) return;
      setCredentials((current) =>
        upsertCredentialInList(current ?? [], saved).sort(compareCredentialNames)
      );
      setInfo(
        `${saved.created ? "Added" : "Updated"} credential ${saved.name}. Values are write-only after save.`
      );
      resetForm();
    } catch (e) {
      if (currentOrgIdRef.current === orgId) {
        setFormError(e instanceof Error ? e.message : String(e));
      }
    } finally {
      if (currentOrgIdRef.current === orgId) {
        setSaving(false);
      }
    }
  }

  async function handleRemove() {
    if (!pendingRemove || !canManage) return;
    const target = pendingRemove;
    const orgId = ctx.currentOrg.id;
    setRemoving(true);
    setRemoveError(null);
    setInfo(null);
    try {
      await deleteCredential(orgId, target.name);
      if (currentOrgIdRef.current !== orgId) return;
      setCredentials((current) =>
        current?.filter((credential) => credential.name !== target.name) ??
        current
      );
      if (editingName === target.name) {
        resetForm();
        setFormError(null);
      }
      setPendingRemove(null);
      setInfo(`Removed credential ${target.name}.`);
    } catch (e) {
      if (currentOrgIdRef.current === orgId) {
        setRemoveError(e instanceof Error ? e.message : String(e));
      }
    } finally {
      if (currentOrgIdRef.current === orgId) {
        setRemoving(false);
      }
    }
  }

  return (
    <div className="px-6 py-6">
      <div className="mb-6 flex items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-medium">Credentials</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Runtime secrets for {ctx.currentOrg.name}. Values are encrypted and
            write-only.
          </p>
        </div>
      </div>

      {!canManage ? (
        <Card>
          <CardHeader>
            <CardTitle>Admin Access Required</CardTitle>
            <CardDescription>
              Only organization owners and admins can manage runtime credentials.
            </CardDescription>
          </CardHeader>
        </Card>
      ) : (
        <div className="flex flex-col gap-6">
          {loadError ? <ErrorBanner message={loadError} /> : null}
          {info ? (
            <div className="border border-brand/40 bg-brand/10 p-3 text-sm">
              {info}
            </div>
          ) : null}

          <Card>
            <CardHeader>
              <CardTitle>
                {editingName ? `Update ${editingName}` : "Add Credential"}
              </CardTitle>
              <CardDescription>
                Store a secret by the same environment-variable name referenced in
                <code className="mx-1 rounded bg-muted px-1 py-0.5 text-xs">
                  dari.yml
                </code>
                . The value cannot be read back later.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <form
                onSubmit={handleSubmit}
                className="grid gap-3 md:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)_auto] md:items-start"
              >
                <div className="space-y-1.5">
                  <label
                    htmlFor="credential-name"
                    className="text-xs uppercase tracking-widest text-muted-foreground"
                  >
                    Name
                  </label>
                  <Input
                    id="credential-name"
                    value={name}
                    onChange={(event) => setName(event.target.value)}
                    placeholder="OPENAI_API_KEY"
                    disabled={saving || editingName !== null}
                    autoCapitalize="off"
                    spellCheck={false}
                    className="font-mono"
                  />
                </div>
                <div className="space-y-1.5">
                  <label
                    htmlFor="credential-value"
                    className="text-xs uppercase tracking-widest text-muted-foreground"
                  >
                    Value
                  </label>
                  <Input
                    id="credential-value"
                    type="password"
                    value={value}
                    onChange={(event) => setValue(event.target.value)}
                    placeholder="Paste secret value"
                    disabled={saving}
                    autoComplete="new-password"
                  />
                </div>
                <div className="flex gap-2 pt-5">
                  <Button
                    type="submit"
                    size="sm"
                    disabled={saving || !name.trim() || value.length === 0}
                    className="shrink-0"
                  >
                    {saving ? "Saving…" : editingName ? "Update" : "Add"}
                  </Button>
                  {editingName ? (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={saving}
                      onClick={() => {
                        resetForm();
                        setFormError(null);
                      }}
                    >
                      Cancel
                    </Button>
                  ) : null}
                </div>
              </form>
              {formError ? (
                <p className="mt-3 text-xs text-destructive-foreground">
                  {formError}
                </p>
              ) : null}
            </CardContent>
          </Card>

          {credentials === null && !loadError ? (
            <div className="text-sm text-muted-foreground">Loading…</div>
          ) : loadError ? null : visibleCredentials.length === 0 ? (
            <div className="border border-border bg-muted/20 p-4 text-sm text-muted-foreground">
              No runtime credentials yet. Add one for explicit BYOK fields or
              sandbox secrets in your manifest.
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              {visibleCredentials.map((credential) => (
                <Card key={credential.id}>
                  <CardHeader className="flex flex-row items-start justify-between gap-3 space-y-0">
                    <div className="min-w-0">
                      <CardTitle className="truncate font-mono text-base">
                        {credential.name}
                      </CardTitle>
                      <CardDescription>
                        Updated {formatDateTime(credential.updated_at)}
                      </CardDescription>
                    </div>
                    <div className="flex shrink-0 items-center gap-1">
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => startUpdate(credential)}
                        disabled={saving || removing}
                        aria-label={`Update ${credential.name}`}
                        className="h-8 px-2"
                      >
                        <Pencil className="h-3.5 w-3.5" />
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => setPendingRemove(credential)}
                        disabled={saving || removing}
                        aria-label={`Remove ${credential.name}`}
                        className="h-8 px-2 text-destructive-foreground hover:bg-destructive/10 hover:text-destructive-foreground"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  </CardHeader>
                  <CardContent className="flex flex-col gap-1 text-xs text-muted-foreground">
                    <div>
                      <span className="uppercase tracking-widest">Created</span>{" "}
                      <span className="text-foreground">
                        {formatDateTime(credential.created_at)}
                      </span>
                    </div>
                    <div>
                      <span className="uppercase tracking-widest">Last Used</span>{" "}
                      <span className="text-foreground">
                        {credential.last_used_at
                          ? formatDateTime(credential.last_used_at)
                          : "Never"}
                      </span>
                    </div>
                  </CardContent>
                </Card>
              ))}
            </div>
          )}
        </div>
      )}

      <ConfirmDialog
        open={pendingRemove !== null}
        onOpenChange={(open) => {
          if (!open && !removing) {
            setPendingRemove(null);
            setRemoveError(null);
          }
        }}
        title={
          pendingRemove
            ? `Remove credential ${pendingRemove.name}?`
            : "Remove credential?"
        }
        description="Deploys or sessions that reference this credential will fail until you add it again."
        confirmLabel="Remove"
        cancelLabel="Cancel"
        variant="destructive"
        confirming={removing}
        onConfirm={handleRemove}
        error={removeError}
      />
    </div>
  );
}

function ErrorBanner({ message }: { message: string }) {
  return (
    <div className="border border-destructive/50 bg-destructive/10 p-3 text-sm">
      {message}
    </div>
  );
}

function compareCredentialNames(
  left: OrganizationCredential,
  right: OrganizationCredential
): number {
  return left.name.localeCompare(right.name, undefined, { sensitivity: "base" });
}

function upsertCredentialInList(
  credentials: OrganizationCredential[],
  next: OrganizationCredential
): OrganizationCredential[] {
  return [
    next,
    ...credentials.filter((credential) => credential.name !== next.name),
  ];
}
