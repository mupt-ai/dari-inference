import {
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { useOutletContext } from "react-router-dom";
import { Pencil, Plus, Trash2, X } from "lucide-react";

import { ProviderCredentials } from "@/components/ProviderCredentials";
import { SubscriptionCredentials } from "@/components/SubscriptionCredentials";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import {
  DIALOG_CONTENT_CLASS,
  DIALOG_OVERLAY_CLASS,
} from "@/components/ui/dialog-classes";
import { Input } from "@/components/ui/input";
import {
  deleteCredential,
  listCredentials,
  upsertCredential,
  type AwsAssumeRoleTrust,
  type OrganizationCredential,
} from "@/lib/auth";
import {
  normalizedCredentialName,
  validateCredentialName,
} from "@/lib/credentials";
import { cn, formatDateTime } from "@/lib/utils";
import { useRouterModelCatalog } from "@/hooks/useRouterModelCatalog";
import type { AppContext } from "@/routes/AppLayout";

export default function Credentials() {
  const ctx = useOutletContext<AppContext>();
  const canManage =
    ctx.currentOrg.role === "owner" || ctx.currentOrg.role === "admin";
  const { groups: modelGroups, error: modelGroupsError } =
    useRouterModelCatalog(ctx.currentOrg.id);
  const [credentials, setCredentials] =
    useState<OrganizationCredential[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [personalSubscriptionsAllowed, setPersonalSubscriptionsAllowed] =
    useState<boolean | null>(null);
  const [awsAssumeRole, setAwsAssumeRole] = useState<AwsAssumeRoleTrust | null>(
    null,
  );
  const [planNoticeDismissed, setPlanNoticeDismissed] = useState(false);
  const [name, setName] = useState("");
  const [value, setValue] = useState("");
  const [editingName, setEditingName] = useState<string | null>(null);
  const [secretDialogOpen, setSecretDialogOpen] = useState(false);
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
    setPersonalSubscriptionsAllowed(null);
    setAwsAssumeRole(null);
    setPlanNoticeDismissed(false);
    listCredentials(ctx.currentOrg.id)
      .then(
        ({
          credentials: items,
          personal_subscriptions_allowed,
          aws_assume_role,
        }) => {
          if (cancelled) return;
          setCredentials(items);
          setPersonalSubscriptionsAllowed(personal_subscriptions_allowed);
          setAwsAssumeRole(aws_assume_role);
        },
      )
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
    setSecretDialogOpen(false);
  }, [ctx.currentOrg.id]);

  const organizationCredentials = useMemo(
    () =>
      (credentials ?? [])
        .filter(
          (credential) =>
            credential.credential_scope === "organization" &&
            credential.credential_kind === "secret" &&
            credential.provider === null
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
    setSecretDialogOpen(true);
  }

  function startAdd() {
    resetForm();
    setFormError(null);
    setInfo(null);
    setSecretDialogOpen(true);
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
      setSecretDialogOpen(false);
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
            Provider credentials, subscription logins, and other organization
            secrets. Values are write-only.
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
          <h2 className="text-sm font-medium">Personal Subscriptions</h2>
          {credentials === null && !loadError ? (
            <div className="text-sm text-muted-foreground">Loading…</div>
          ) : (
            <SubscriptionCredentials
              organizationId={ctx.currentOrg.id}
              credentials={credentials ?? []}
              planRequired={
                personalSubscriptionsAllowed === false && !planNoticeDismissed
              }
              onDismissPlanNotice={() => setPlanNoticeDismissed(true)}
              disabled={saving || removing || Boolean(loadError)}
              onSaved={(credential) => {
                setCredentials((current) =>
                  upsertCredentialInList(current ?? [], credential).sort(
                    compareCredentialNames,
                  ),
                );
              }}
              onRequestRemove={setPendingRemove}
              onInfo={setInfo}
            />
          )}
        </section>

        <section className="space-y-3">
          {modelGroupsError ? <ErrorBanner message={modelGroupsError} /> : null}
          <ProviderCredentials
            organizationId={ctx.currentOrg.id}
            credentials={credentials ?? []}
            modelGroups={modelGroups}
            awsAssumeRole={awsAssumeRole}
            disabled={!canManage || saving || removing || Boolean(loadError)}
            onChanged={(credential, deleted) => {
              setCredentials((current) => {
                if (deleted) {
                  return (
                    current?.filter((item) => item.id !== credential.id) ?? current
                  );
                }
                return upsertCredentialInList(current ?? [], credential).sort(
                  compareCredentialNames,
                );
              });
            }}
          />
        </section>

        <section className="space-y-3">
          <div className="flex items-center justify-between gap-3">
            <h2 className="text-sm font-medium">Other Organization Secrets</h2>
            {canManage ? (
              <Button
                type="button"
                size="sm"
                disabled={saving || removing || Boolean(loadError)}
                onClick={startAdd}
              >
                <Plus className="mr-2 size-3.5" aria-hidden="true" />
                Add Secret
              </Button>
            ) : null}
          </div>

          {!canManage ? (
            <div className="border border-border bg-muted/20 p-4">
              <p className="text-sm font-medium">Admin Access Required</p>
              <p className="mt-1 text-xs text-muted-foreground">
                Only owners and admins can manage organization secrets.
              </p>
            </div>
          ) : credentials === null && !loadError ? (
            <div className="text-sm text-muted-foreground">Loading…</div>
          ) : loadError ? null : organizationCredentials.length === 0 ? (
            <div className="border border-border bg-muted/20 p-4 text-sm text-muted-foreground">
              No organization secrets yet.
            </div>
          ) : (
            <div className="overflow-x-auto border border-border bg-card">
              <table className="w-full min-w-[560px] table-fixed">
                <thead>
                  <tr className="border-b border-border text-left text-[11px] uppercase tracking-widest text-muted-foreground">
                    <th className="w-[63%] px-3 py-2 font-normal">Name</th>
                    <th className="w-[14%] px-3 py-2 font-normal">Last Used</th>
                    <th className="w-[15%] px-3 py-2 font-normal">Updated</th>
                    <th className="w-[8%] px-3 py-2 font-normal">
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {organizationCredentials.map((credential) => (
                    <tr
                      key={credential.id}
                      className="transition-colors hover:bg-muted/30"
                    >
                      <td className="px-3 py-2.5 font-mono text-xs font-medium text-foreground">
                        <span className="block truncate">{credential.name}</span>
                      </td>
                      <td className="px-3 py-2.5 text-xs text-muted-foreground">
                        {credential.last_used_at
                          ? formatDateTime(credential.last_used_at)
                          : "Never"}
                      </td>
                      <td className="px-3 py-2.5 text-xs text-muted-foreground">
                        {formatDateTime(credential.updated_at)}
                      </td>
                      <td className="px-3 py-2.5">
                        <div className="flex items-center justify-end gap-1">
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            onClick={() => startUpdate(credential)}
                            disabled={saving || removing}
                            aria-label={`Update ${credential.name}`}
                            className="size-7"
                          >
                            <Pencil className="size-3.5" aria-hidden="true" />
                          </Button>
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            onClick={() => setPendingRemove(credential)}
                            disabled={saving || removing}
                            aria-label={`Remove ${credential.name}`}
                            className="size-7 text-destructive-foreground hover:bg-destructive/10 hover:text-destructive-foreground"
                          >
                            <Trash2 className="size-3.5" aria-hidden="true" />
                          </Button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>

      <DialogPrimitive.Root
        open={secretDialogOpen}
        onOpenChange={(open) => {
          if (saving) return;
          setSecretDialogOpen(open);
          if (!open) {
            resetForm();
            setFormError(null);
          }
        }}
      >
        <DialogPrimitive.Portal>
          <DialogPrimitive.Overlay className={DIALOG_OVERLAY_CLASS} />
          <DialogPrimitive.Content
            className={cn(
              DIALOG_CONTENT_CLASS,
              "max-h-[calc(100vh-2rem)] max-w-lg overflow-y-auto border border-border p-0 shadow-none",
            )}
          >
            <div className="flex items-center justify-between gap-4 border-b border-border px-4 py-3">
              <div>
                <DialogPrimitive.Title className="text-sm font-medium">
                  {editingName
                    ? "Update Organization Secret"
                    : "Add Organization Secret"}
                </DialogPrimitive.Title>
                <DialogPrimitive.Description className="mt-1 text-xs text-muted-foreground">
                  Values remain write-only after save.
                </DialogPrimitive.Description>
              </div>
              <DialogPrimitive.Close asChild>
                <button
                  type="button"
                  aria-label="Close Organization Secret Dialog"
                  disabled={saving}
                  className="inline-flex size-7 items-center justify-center text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                >
                  <X className="size-4" aria-hidden="true" />
                </button>
              </DialogPrimitive.Close>
            </div>

            <form onSubmit={handleSubmit}>
              <fieldset className="space-y-4 px-4 py-4" disabled={saving}>
                <label htmlFor="credential-name" className="block space-y-1.5">
                  <span className="text-[11px] uppercase tracking-widest text-muted-foreground">
                    Name
                  </span>
                  <Input
                    id="credential-name"
                    value={name}
                    onChange={(event) => setName(event.target.value)}
                    placeholder="OPENAI_API_KEY"
                    disabled={editingName !== null}
                    autoCapitalize="off"
                    spellCheck={false}
                    className="font-mono"
                    autoFocus={!editingName}
                  />
                </label>
                <label htmlFor="credential-value" className="block space-y-1.5">
                  <span className="text-[11px] uppercase tracking-widest text-muted-foreground">
                    Value
                  </span>
                  <Input
                    id="credential-value"
                    type="password"
                    value={value}
                    onChange={(event) => setValue(event.target.value)}
                    placeholder={editingName ? "Enter replacement value" : "Paste secret value"}
                    autoComplete="new-password"
                    autoFocus={editingName !== null}
                  />
                </label>

                {formError ? (
                  <p
                    className="border border-destructive/50 bg-destructive/10 p-3 text-xs text-destructive"
                    role="alert"
                  >
                    {formError}
                  </p>
                ) : null}
              </fieldset>

              <div className="flex justify-end border-t border-border px-4 py-3">
                <Button
                  type="submit"
                  size="sm"
                  disabled={saving || !name.trim() || value.length === 0}
                >
                  {saving ? "Saving…" : editingName ? "Update" : "Add Secret"}
                </Button>
              </div>
            </form>
          </DialogPrimitive.Content>
        </DialogPrimitive.Portal>
      </DialogPrimitive.Root>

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
