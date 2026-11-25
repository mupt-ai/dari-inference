import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useOutletContext, useSearchParams } from "react-router-dom";

import { PersonalEndpoints } from "@/components/PersonalEndpoints";
import { ProviderCredentials } from "@/components/ProviderCredentials";
import {
  SubscriptionCredentials,
  subscriptionTitle,
} from "@/components/SubscriptionCredentials";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import {
  deleteSubscriptionCredential,
  listCredentials,
  type AwsAssumeRoleTrust,
  type LocalSubscription,
  type OrganizationCredential,
} from "@/lib/auth";
import { useRouterModelCatalog } from "@/hooks/useRouterModelCatalog";
import type { AppContext } from "@/routes/AppLayout";
import { cn } from "@/lib/utils";

// What is connected, and the endpoints that use it.
const TABS = [
  ["credentials", "Credentials"],
  ["endpoints", "Endpoints"],
] as const;

export default function Credentials() {
  const ctx = useOutletContext<AppContext>();
  const canManage =
    ctx.currentOrg.role === "owner" || ctx.currentOrg.role === "admin";
  const { groups: modelGroups, error: modelGroupsError } =
    useRouterModelCatalog(ctx.currentOrg.id);
  const [credentials, setCredentials] =
    useState<OrganizationCredential[] | null>(null);
  const [localSubscriptions, setLocalSubscriptions] = useState<LocalSubscription[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const [awsAssumeRole, setAwsAssumeRole] = useState<AwsAssumeRoleTrust | null>(
    null,
  );
  const [info, setInfo] = useState<string | null>(null);
  const [pendingRemove, setPendingRemove] =
    useState<OrganizationCredential | null>(null);
  const [removing, setRemoving] = useState(false);
  const [removeError, setRemoveError] = useState<string | null>(null);
  const [searchParams, setSearchParams] = useSearchParams();
  const tab =
    searchParams.get("tab") === "endpoints" ? "endpoints" : "credentials";
  const currentOrgIdRef = useRef(ctx.currentOrg.id);
  const refreshGenerationRef = useRef(0);

  useLayoutEffect(() => {
    currentOrgIdRef.current = ctx.currentOrg.id;
  }, [ctx.currentOrg.id]);

  useEffect(() => {
    let cancelled = false;
    setCredentials(null);
    setLocalSubscriptions([]);
    setLoadError(null);
    setAwsAssumeRole(null);
    const orgId = ctx.currentOrg.id;
    // Show the last saved plan usage at once, then re-read it from the
    // providers, which takes a second or more.
    listCredentials(orgId)
      .then(({ credentials: items, local_subscriptions, aws_assume_role }) => {
        if (cancelled) return;
        setCredentials(items);
        setLocalSubscriptions(local_subscriptions);
        setAwsAssumeRole(aws_assume_role);
        listCredentials(orgId, { refreshUsage: true })
          .then(({ credentials: refreshed }) => {
            if (cancelled) return;
            // Only usage is taken, so an edit made meanwhile is kept.
            const usage = new Map(refreshed.map((item) => [item.id, item.usage]));
            setCredentials((current) =>
              current?.map((item) =>
                usage.has(item.id)
                  ? { ...item, usage: usage.get(item.id) ?? null }
                  : item,
              ) ?? null,
            );
          })
          // The saved readings stay on screen.
          .catch(() => {});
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
    setInfo(null);
    setPendingRemove(null);
    setRemoveError(null);
    setRemoving(false);
    setRefreshError(null);
  }, [ctx.currentOrg.id]);

  // Saving or removing one subscription can change which of its siblings is
  // active, so the list is re-read from the server afterwards. Only the
  // latest refresh applies, so a slow earlier one cannot restore stale rows.
  function refreshCredentials() {
    const orgId = ctx.currentOrg.id;
    const generation = ++refreshGenerationRef.current;
    const isLatest = () =>
      currentOrgIdRef.current === orgId && refreshGenerationRef.current === generation;
    listCredentials(orgId, { refreshUsage: true })
      .then(({ credentials: items, local_subscriptions }) => {
        if (isLatest()) {
          setCredentials(items);
          setLocalSubscriptions(local_subscriptions);
          setRefreshError(null);
        }
      })
      .catch((error: unknown) => {
        if (isLatest()) {
          const message = error instanceof Error ? error.message : String(error);
          setRefreshError(`Could not refresh credentials after an update: ${message}`);
        }
      });
  }

  async function handleRemove() {
    if (!pendingRemove) return;
    const target = pendingRemove;
    const orgId = ctx.currentOrg.id;
    setRemoving(true);
    setRemoveError(null);
    setInfo(null);
    try {
      await deleteSubscriptionCredential(orgId, target.name);
      if (currentOrgIdRef.current !== orgId) return;
      setCredentials((current) =>
        current?.filter((credential) => credential.id !== target.id) ?? current
      );
      setPendingRemove(null);
      setInfo(`Disconnected ${subscriptionTitle(target)}.`);
      refreshCredentials();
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
      <h1 className="mb-6 text-xl font-medium">Subscriptions & Keys</h1>

      <div
        className="mb-6 inline-flex h-9 overflow-hidden rounded-md border border-input bg-muted/20 text-[13px]"
        role="group"
        aria-label="Show credentials or endpoints"
      >
        {TABS.map(([value, label]) => (
          <button
            key={value}
            type="button"
            aria-pressed={tab === value}
            onClick={() =>
              setSearchParams(
                (params) => {
                  if (value === "endpoints") params.set("tab", value);
                  else params.delete("tab");
                  return params;
                },
                { replace: true },
              )
            }
            className={cn(
              "h-full border-l border-border px-3 first:border-l-0 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring",
              tab === value
                ? "bg-foreground/15 text-foreground"
                : "text-muted-foreground hover:bg-foreground/5 hover:text-foreground",
            )}
          >
            {label}
          </button>
        ))}
      </div>

      <div className="flex flex-col gap-8">
        {loadError ? <ErrorBanner message={loadError} /> : null}
        {info ? (
          <div className="rounded-md border border-brand/40 bg-brand/10 p-3 text-sm">
            {info}
          </div>
        ) : null}
        {refreshError ? (
          <div
            role="alert"
            aria-live="polite"
            className="flex items-center justify-between gap-3 rounded-md border border-destructive/50 bg-destructive/10 p-3 text-sm"
          >
            <span>{refreshError}</span>
            <Button type="button" variant="ghost" size="sm" onClick={refreshCredentials}>
              Retry Refresh
            </Button>
          </div>
        ) : null}

        {tab === "endpoints" ? (
          <section>
            <PersonalEndpoints />
          </section>
        ) : (
          <>
            <section className="space-y-4">
              {credentials === null && !loadError ? (
                <>
                  <h2 className="text-base font-medium">Personal Subscriptions</h2>
                  <div className="text-sm text-muted-foreground">Loading…</div>
                </>
              ) : (
                <SubscriptionCredentials
                  organizationId={ctx.currentOrg.id}
                  credentials={credentials ?? []}
                  localSubscriptions={localSubscriptions}
                  disabled={removing || Boolean(loadError)}
                  onSaved={(credential) => {
                    setCredentials((current) =>
                      upsertCredentialInList(current ?? [], credential).sort(
                        compareCredentialNames,
                      ),
                    );
                    refreshCredentials();
                  }}
                  onRequestRemove={setPendingRemove}
                  onInfo={setInfo}
                  onLocalConnected={refreshCredentials}
                />
              )}
            </section>

            <section className="space-y-4">
              {modelGroupsError ? <ErrorBanner message={modelGroupsError} /> : null}
              <ProviderCredentials
                organizationId={ctx.currentOrg.id}
                credentials={credentials ?? []}
                modelGroups={modelGroups}
                awsAssumeRole={awsAssumeRole}
                disabled={!canManage || removing || Boolean(loadError)}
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
          </>
        )}
      </div>

      <ConfirmDialog
        open={pendingRemove !== null}
        onOpenChange={(open) => {
          if (!open && !removing) {
            setPendingRemove(null);
            setRemoveError(null);
          }
        }}
        title={`Disconnect ${pendingRemove ? subscriptionTitle(pendingRemove) : "Subscription"}?`}
        description="Routers with fallback enabled will use their configured provider credential; strict routers will fail before dispatch."
        confirmLabel="Disconnect"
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
    <div className="rounded-md border border-destructive/50 bg-destructive/10 p-3 text-sm">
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
