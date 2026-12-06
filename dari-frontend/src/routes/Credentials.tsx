import { useEffect, useState } from "react";
import { useOutletContext, useSearchParams } from "react-router-dom";

import { PersonalEndpoints } from "@/components/LinkGrants";
import { PersonalPlans } from "@/components/PersonalPlans";
import { ProviderCredentials } from "@/components/ProviderCredentials";
import {
  listCredentials,
  type AwsAssumeRoleTrust,
  type OrganizationCredential,
} from "@/lib/auth";
import { useRouterModelCatalog } from "@/hooks/useRouterModelCatalog";
import type { AppContext } from "@/routes/AppLayout";
import { cn } from "@/lib/utils";

// The organization's provider credentials, the user's own plans and keys, and
// the endpoints and apps that use those.
const TABS = [
  ["organization", "Organization Credentials"],
  ["personal", "Personal Credentials"],
  ["endpoints", "Endpoints"],
] as const;
type Tab = (typeof TABS)[number][0];

export default function Credentials() {
  const ctx = useOutletContext<AppContext>();
  const canManage =
    ctx.currentOrg.role === "owner" || ctx.currentOrg.role === "admin";
  const { groups: modelGroups, error: modelGroupsError } =
    useRouterModelCatalog(ctx.currentOrg.id);
  const [credentials, setCredentials] =
    useState<OrganizationCredential[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [awsAssumeRole, setAwsAssumeRole] = useState<AwsAssumeRoleTrust | null>(
    null,
  );
  const [searchParams, setSearchParams] = useSearchParams();
  // A `?buy=<provider>` link, from the usage-limit error, is for a plan.
  const tab: Tab =
    TABS.map(([value]) => value).find(
      (value) => value === searchParams.get("tab"),
    ) ?? (searchParams.has("buy") ? "personal" : "organization");

  useEffect(() => {
    let cancelled = false;
    setCredentials(null);
    setLoadError(null);
    setAwsAssumeRole(null);
    const orgId = ctx.currentOrg.id;
    listCredentials(orgId)
      .then(({ credentials: items, aws_assume_role }) => {
        if (cancelled) return;
        setCredentials(items);
        setAwsAssumeRole(aws_assume_role);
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

  return (
    <div className="px-6 py-6">
      <h1 className="mb-6 text-xl font-medium">Subscriptions & Keys</h1>

      <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
      <div
        className="inline-flex h-9 overflow-hidden rounded-md border border-input bg-muted/20 text-[13px]"
        role="group"
        aria-label="Show organization credentials, personal credentials, or endpoints"
      >
        {TABS.map(([value, label]) => (
          <button
            key={value}
            type="button"
            aria-pressed={tab === value}
            onClick={() =>
              setSearchParams(
                (params) => {
                  if (value === "organization") params.delete("tab");
                  else params.set("tab", value);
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
      </div>

      <div className="flex flex-col gap-8">
        {tab === "endpoints" ? (
          <section>
            <PersonalEndpoints />
          </section>
        ) : tab === "personal" ? (
          <PersonalPlans harnesses />
        ) : (
          <section className="space-y-4">
            {loadError ? <ErrorBanner message={loadError} /> : null}
            {modelGroupsError ? <ErrorBanner message={modelGroupsError} /> : null}
            <ProviderCredentials
              organizationId={ctx.currentOrg.id}
              credentials={credentials ?? []}
              modelGroups={modelGroups}
              awsAssumeRole={awsAssumeRole}
              disabled={!canManage || Boolean(loadError)}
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
        )}
      </div>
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
