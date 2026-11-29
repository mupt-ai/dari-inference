import { useEffect, useState } from "react";
import { Building2, Search } from "lucide-react";

import {
  Banner,
  DetailSkeleton,
  EmptyState,
} from "@/components/admin/AdminFeedback";
import { OrganizationDetail } from "@/components/admin/OrganizationDetail";
import { GrantSheet } from "@/components/admin/OrganizationSheets";
import { OrganizationSearchResults } from "@/components/admin/OrganizationSearchResults";
import { HelpTooltip } from "@/components/EvalFormSections";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Input } from "@/components/ui/input";
import {
  eraseAdminUser,
  getAdminOrganizationDetail,
  searchAdminOrganizations,
  updateAdminComplimentaryPro,
  updateAdminRouterRetention,
  type AdminLinkTerms,
  type AdminOrganizationDetail,
  type AdminOrganizationSummary,
  type AdminRouterSummary,
  type AdminUserSummary,
} from "@/lib/admin";
import { formatUsd } from "@/lib/utils";

export function OrganizationAdminPanel({
  active,
  currentOrgId,
  onSwitchOrg,
}: {
  active: boolean;
  currentOrgId: string;
  onSwitchOrg: (organizationId: string) => Promise<void>;
}) {
  const [query, setQuery] = useState("");
  const [includeDeleted, setIncludeDeleted] = useState(false);
  const [results, setResults] = useState<AdminOrganizationSummary[]>([]);
  const [detail, setDetail] = useState<AdminOrganizationDetail | null>(null);
  const [searching, setSearching] = useState(false);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [hasSearched, setHasSearched] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [grantOpen, setGrantOpen] = useState(false);
  const [switchingOrgId, setSwitchingOrgId] = useState<string | null>(null);
  const [updatingRouterId, setUpdatingRouterId] = useState<string | null>(null);
  const [updatingComplimentaryPro, setUpdatingComplimentaryPro] =
    useState(false);
  const [erasingUser, setErasingUser] = useState<AdminUserSummary | null>(
    null,
  );
  const [eraseEmail, setEraseEmail] = useState("");
  const [erasing, setErasing] = useState(false);
  const [eraseError, setEraseError] = useState<string | null>(null);

  useEffect(() => {
    const trimmed = query.trim();
    if (trimmed.length < 2) {
      setResults([]);
      setHasSearched(false);
      return;
    }
    if (!active) return;

    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      setSearching(true);
      setHasSearched(true);
      searchAdminOrganizations(trimmed, { includeDeleted })
        .then((next) => {
          if (!controller.signal.aborted) setResults(next.organizations);
        })
        .catch((e) => {
          if (!controller.signal.aborted) {
            setError(e instanceof Error ? e.message : String(e));
          }
        })
        .finally(() => {
          if (!controller.signal.aborted) setSearching(false);
        });
    }, 250);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [active, includeDeleted, query]);

  const selectOrganization = async (org: AdminOrganizationSummary) => {
    setError(null);
    setInfo(null);
    setQuery("");
    setLoadingDetail(true);
    try {
      setDetail(await getAdminOrganizationDetail(org.id));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoadingDetail(false);
    }
  };

  const refreshDetail = async () => {
    if (!detail) return;
    try {
      setDetail(await getAdminOrganizationDetail(detail.organization.id));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const clearSelection = () => {
    setDetail(null);
    setInfo(null);
    setError(null);
  };

  const switchToOrganization = async (org: AdminOrganizationSummary) => {
    if (org.deleted_at) return;
    setError(null);
    setInfo(null);
    setSwitchingOrgId(org.id);
    try {
      await onSwitchOrg(org.id);
      setInfo(`Switched to ${org.name}.`);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSwitchingOrgId(null);
    }
  };

  const handleGranted = (orgName: string, amount: string) => {
    setError(null);
    setInfo(`Granted ${formatUsd(amount)} to ${orgName}.`);
    setGrantOpen(false);
    void refreshDetail();
  };

  const updateRouterRetention = async (
    router: AdminRouterSummary,
    zdr: boolean,
  ) => {
    if (!detail) return;
    setError(null);
    setInfo(null);
    setUpdatingRouterId(router.id);
    try {
      const updated = await updateAdminRouterRetention(
        detail.organization.id,
        router.id,
        { zdr },
      );
      setDetail((current) => {
        if (!current) return current;
        return {
          ...current,
          routers: current.routers.map((item) =>
            item.id === updated.id ? updated : item,
          ),
        };
      });
      setInfo(
        `${updated.zdr ? "Enabled" : "Disabled"} Zero Data Retention for ${updated.name}.`,
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setUpdatingRouterId(null);
    }
  };

  const updateComplimentaryPro = async (
    org: AdminOrganizationSummary,
    enabled: boolean,
  ) => {
    if (!detail) return;
    setError(null);
    setInfo(null);
    setUpdatingComplimentaryPro(true);
    try {
      const updated = await updateAdminComplimentaryPro(org.id, {
        enabled,
      });
      setDetail((current) =>
        current ? { ...current, organization: updated } : current,
      );
      setInfo(
        enabled
          ? `Granted complimentary Pro to ${updated.name}.`
          : `Revoked complimentary Pro from ${updated.name}.`,
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setUpdatingComplimentaryPro(false);
    }
  };

  const handleLinkTermsSaved = (terms: AdminLinkTerms) => {
    setError(null);
    setDetail((current) =>
      current ? { ...current, link_terms: terms } : current,
    );
    const name = detail?.organization.name ?? "the organization";
    setInfo(
      terms.free_users_per_month === null && terms.price_per_user_usd === null
        ? `${name} has the standard Dari Link terms.`
        : `Saved ${name}'s Dari Link terms.`,
    );
  };

  const openErase = (user: AdminUserSummary) => {
    setErasingUser(user);
    setEraseEmail("");
    setEraseError(null);
  };

  const confirmErase = async () => {
    if (!erasingUser) return;
    setErasing(true);
    setEraseError(null);
    try {
      const result = await eraseAdminUser(erasingUser.user_id, {
        confirm_email: eraseEmail,
      });
      setErasingUser(null);
      setError(null);
      setInfo(
        `Erased ${erasingUser.email ?? erasingUser.phone} (${result.user_id}): ` +
          `${result.erased_organization_ids.length} organizations erased, ` +
          `${result.left_organization_ids.length} left, ` +
          `${result.credentials_wiped} credentials wiped, ` +
          `${result.api_keys_revoked} API keys revoked, ` +
          `${result.routing_requests_deleted} requests and ` +
          `${result.blobs_deleted} stored payloads deleted.`,
      );
      void refreshDetail();
    } catch (e) {
      setEraseError(e instanceof Error ? e.message : String(e));
    } finally {
      setErasing(false);
    }
  };

  const selected = detail?.organization ?? null;
  const showingResults = query.trim().length >= 2;

  return (
    <section hidden={!active}>
      {error ? (
        <Banner variant="error" onDismiss={() => setError(null)}>
          {error}
        </Banner>
      ) : null}
      {info ? (
        <Banner variant="success" onDismiss={() => setInfo(null)}>
          {info}
        </Banner>
      ) : null}

      <Card className="mb-6">
        <CardHeader>
          <div className="flex items-start gap-2.5">
            <Building2 className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
            <div>
              <CardTitle className="inline-flex items-center gap-1.5 text-base">
                Organizations
                <HelpTooltip label="About Organizations">
                  Search for an organization to inspect users and usage, or grant
                  credits.
                </HelpTooltip>
              </CardTitle>
            </div>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
            <div className="relative flex-1 sm:max-w-md">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
              <Input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search By Name, Slug, ID, Or Creator Email"
                className="pl-9"
              />
            </div>
            <label className="flex shrink-0 items-center gap-2 text-sm text-muted-foreground sm:px-1">
              <Checkbox
                checked={includeDeleted}
                onChange={(e) => setIncludeDeleted(e.target.checked)}
              />
              Include Deleted
            </label>
          </div>

          {showingResults ? (
            <OrganizationSearchResults
              searching={searching}
              hasSearched={hasSearched}
              results={results}
              currentOrgId={currentOrgId}
              switchingOrgId={switchingOrgId}
              onSelect={selectOrganization}
              onSwitch={switchToOrganization}
            />
          ) : loadingDetail ? (
            <DetailSkeleton />
          ) : detail ? (
            <OrganizationDetail
              detail={detail}
              currentOrgId={currentOrgId}
              switchingOrgId={switchingOrgId}
              onBack={clearSelection}
              onGrant={() => setGrantOpen(true)}
              onSwitch={switchToOrganization}
              updatingRouterId={updatingRouterId}
              onUpdateRouterRetention={updateRouterRetention}
              updatingComplimentaryPro={updatingComplimentaryPro}
              onUpdateComplimentaryPro={updateComplimentaryPro}
              onEraseUser={openErase}
              onLinkTermsSaved={handleLinkTermsSaved}
            />
          ) : (
            <EmptyState>
              Type at least 2 characters to search. Results are limited so the
              admin page never loads every organization.
            </EmptyState>
          )}
        </CardContent>
      </Card>

      <ConfirmDialog
        open={erasingUser !== null}
        onOpenChange={(open) => {
          if (!open && !erasing) setErasingUser(null);
        }}
        title={erasingUser ? `Erase ${erasingUser.email ?? erasingUser.phone}?` : "Erase User?"}
        description="Permanently erases this user's personal data: wipes their stored credentials, deletes their personal organization's requests and stored payloads, revokes their keys, removes them from shared organizations, and anonymizes their account. Billing records are kept. This cannot be undone."
        confirmLabel="Erase User"
        confirming={erasing}
        confirmDisabled={
          !erasingUser ||
          eraseEmail.trim().toLowerCase() !== (erasingUser.email ?? erasingUser.phone ?? "").toLowerCase()
        }
        variant="destructive"
        onConfirm={() => void confirmErase()}
        error={eraseError}
      >
        <Input
          value={eraseEmail}
          onChange={(e) => setEraseEmail(e.target.value)}
          placeholder="Type The User's Email To Confirm"
          aria-label="Confirm User Email"
          className="mt-4"
        />
      </ConfirmDialog>

      {selected ? (
        <GrantSheet
          open={grantOpen}
          onOpenChange={setGrantOpen}
          target={{ id: selected.id, name: selected.name }}
          onGranted={handleGranted}
        />
      ) : null}
    </section>
  );
}
