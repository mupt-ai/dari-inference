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

import { SubscriptionCredentials } from "@/components/SubscriptionCredentials";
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
  }, [ctx.currentOrg.id]);

  useEffect(() => {
    resetForm();
    setInfo(null);
    setFormError(null);
    setPendingRemove(null);
    setRemoveError(null);
    setSaving(false);
    setRemoving(false);
  }, [ctx.currentOrg.id]);

  const organizationCredentials = useMemo(
    () =>
      (credentials ?? [])
        .filter(
          (credential) =>
            credential.credential_scope === "organization" &&
            credential.credential_kind === "secret"
        )
        .sort(compareCredentialNames),
    [credentials]
  );

  function resetForm() {
    setName("");
    setValue("");
    setEditingName(null);
  }

  function startUpdate(credential: OrganizationCredential) {
    if (credential.credential_kind === "oauth") return;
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
    if (
      !pendingRemove ||
      (pendingRemove.credential_scope === "organization" && !canManage)
    ) {
      return;
    }
    const target = pendingRemove;
    const orgId = ctx.currentOrg.id;
    setRemoving(true);
    setRemoveError(null);
    setInfo(null);
    try {
      await deleteCredential(orgId, target.name, target.credential_scope);
      if (currentOrgIdRef.current !== orgId) return;
      setCredentials((current) =>
        current?.filter((credential) => credential.id !== target.id) ?? current
      );
      if (
        target.credential_scope === "organization" &&
        editingName === target.name
      ) {
        resetForm();
        setFormError(null);
      }
      setPendingRemove(null);
      setInfo(
        target.credential_scope === "user"
          ? "Disconnected OpenAI Subscription."
          : `Removed credential ${target.name}.`
      );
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
            Subscription logins and organization secrets. Values are
            write-only.
          </p>
        </div>
      </div>

      <div className="flex flex-col gap-8">
        {loadError ? <ErrorBanner message={loadError} /> : null}
        {info ? (
          <div className="border border-brand/40 bg-brand/10 p-3 text-sm">
            {info}
          </div>
        ) : null}

        <section className="space-y-3">
          <h2 className="text-sm font-medium">Personal</h2>
          {credentials === null && !loadError ? (
            <div className="text-sm text-muted-foreground">Loading…</div>
          ) : (
            <SubscriptionCredentials
              organizationId={ctx.currentOrg.id}
              credentials={credentials ?? []}
              disabled={saving || removing || Boolean(loadError)}
              onSaved={(credential) => {
                setCredentials((current) =>
                  upsertCredentialInList(current ?? [], credential).sort(
                    compareCredentialNames
                  )
                );
              }}
              onRequestRemove={setPendingRemove}
              onInfo={setInfo}
            />
          )}
        </section>

        <section className="space-y-3">
          <div>
            <h2 className="text-sm font-medium">Organization Secrets</h2>
            <p className="mt-1 text-xs text-muted-foreground">
              Shared with {ctx.currentOrg.name} for router and custom model
              configuration.
            </p>
          </div>

          {!canManage ? (
            <Card>
              <CardHeader>
                <CardTitle>Admin Access Required</CardTitle>
                <CardDescription>
                  Only owners and admins can manage organization secrets.
                </CardDescription>
              </CardHeader>
            </Card>
          ) : (
            <>
              <Card>
                <CardHeader className="p-4 pb-3">
                  <CardTitle className="text-sm">
                    {editingName
                      ? `Update ${editingName}`
                      : "Add API Key Or Secret"}
                  </CardTitle>
                </CardHeader>
                <CardContent className="p-4 pt-0">
                  <form
                    onSubmit={handleSubmit}
                    className="grid gap-3 md:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)_auto] md:items-end"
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
                        placeholder="Paste Secret Value"
                        disabled={saving}
                        autoComplete="new-password"
                      />
                    </div>
                    <div className="flex gap-2">
                      <Button
                        type="submit"
                        disabled={saving || !name.trim() || value.length === 0}
                        className="shrink-0"
                      >
                        {saving ? "Saving…" : editingName ? "Update" : "Add"}
                      </Button>
                      {editingName ? (
                        <Button
                          type="button"
                          variant="outline"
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
              ) : loadError ? null : organizationCredentials.length === 0 ? (
                <div className="border border-border bg-muted/20 p-4 text-sm text-muted-foreground">
                  No organization secrets yet.
                </div>
              ) : (
                <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                  {organizationCredentials.map((credential) => (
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
                      <CardContent className="text-xs text-muted-foreground">
                        <div>
                          <span className="uppercase tracking-widest">
                            Last Used
                          </span>{" "}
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
            </>
          )}
        </section>
      </div>

      <ConfirmDialog
        open={pendingRemove !== null}
        onOpenChange={(open) => {
          if (!open && !removing) {
            setPendingRemove(null);
            setRemoveError(null);
          }
        }}
        title={
          pendingRemove?.credential_scope === "user"
            ? "Disconnect OpenAI Subscription?"
            : pendingRemove
            ? `Remove Credential ${pendingRemove.name}?`
            : "Remove Credential?"
        }
        description={
          pendingRemove?.credential_scope === "user"
            ? "Routers with fallback enabled will use their configured OpenAI credential; strict routers will fail before dispatch."
            : "Resources that reference this credential will fail until you add it again."
        }
        confirmLabel={
          pendingRemove?.credential_scope === "user" ? "Disconnect" : "Remove"
        }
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
    ...credentials.filter(
      (credential) =>
        credential.id !== next.id &&
        !(
          credential.credential_scope === next.credential_scope &&
          credential.name === next.name
        )
    ),
  ];
}
