import { useEffect, useState } from "react";
import { ExternalLink } from "lucide-react";
import { useOutletContext, useSearchParams } from "react-router-dom";

import { LinkComputers } from "@/components/LinkComputers";
import { PersonalApiKeys } from "@/components/PersonalApiKeys";
import { PersonalEndpoints } from "@/components/PersonalEndpoints";
import { ProviderCredentials } from "@/components/ProviderCredentials";
import { SubscriptionCredentials } from "@/components/SubscriptionCredentials";
import {
  listCredentials,
  type AwsAssumeRoleTrust,
  type OrganizationCredential,
} from "@/lib/auth";
import { useRouterModelCatalog } from "@/hooks/useRouterModelCatalog";
import { ROUTING_URL } from "@/lib/env";
import type { LinkDevice, LinkPlan } from "@/lib/linkPlans";
import { listLinkDevices, listLinkPlans } from "@/lib/personalEndpoint";
import type { AppContext } from "@/routes/AppLayout";
import { cn } from "@/lib/utils";

// The organization's provider credentials, the user's own plans and keys, and
// the endpoints that use those.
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
        {/* Apps connected through Dari Link are managed on its own page. */}
        <a
          href={`${ROUTING_URL}/v1/link/connections`}
          target="_blank"
          rel="noreferrer"
          className="inline-flex items-center gap-1.5 text-[13px] text-muted-foreground hover:text-foreground"
        >
          Connected Apps
          <ExternalLink className="size-3.5" aria-hidden="true" />
        </a>
      </div>

      <div className="flex flex-col gap-8">
        {tab === "endpoints" ? (
          <section>
            <PersonalEndpoints />
          </section>
        ) : tab === "personal" ? (
          <PersonalCredentials />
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

// The user's own plans, on whichever computer holds each, and their API keys.
// They belong to the user, so every organization lists the same ones.
function PersonalCredentials() {
  const [plans, setPlans] = useState<LinkPlan[] | null>(null);
  const [devices, setDevices] = useState<LinkDevice[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    Promise.all([listLinkPlans(), listLinkDevices()])
      .then(([items, computers]) => {
        if (cancelled) return;
        setPlans(items);
        setDevices(computers);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  if (plans === null && !error) {
    return <div className="text-sm text-muted-foreground">Loading…</div>;
  }
  // A failed load still offers how to add a plan.
  const listed = plans ?? [];
  return (
    <>
      {error ? <ErrorBanner message={error} /> : null}
      <section>
        <LinkComputers
          devices={devices}
          plans={listed}
          onRenamed={(renamed) => {
            const rename = (device: LinkDevice) =>
              device.id === renamed.id ? renamed : device;
            setDevices((current) => current.map(rename));
            setPlans(
              (current) =>
                current?.map((plan) =>
                  plan.device ? { ...plan, device: rename(plan.device) } : plan,
                ) ?? current,
            );
          }}
        />
      </section>
      <section>
        <SubscriptionCredentials
          plans={listed.filter((plan) => plan.kind !== "api_key")}
        />
      </section>
      <section>
        <PersonalApiKeys
          keys={listed.filter((plan) => plan.kind === "api_key")}
          onRemoved={(removed) =>
            setPlans(
              (current) =>
                current?.filter((plan) => plan.id !== removed.id) ?? current,
            )
          }
        />
      </section>
    </>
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
