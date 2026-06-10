import { useCallback, useEffect, useState, type ComponentType } from "react";
import { Link, NavLink, Outlet, useMatch, useNavigate } from "react-router-dom";
import type { Session } from "@supabase/supabase-js";
import {
  BookOpen,
  Bot,
  Shield,
  ChartNoAxesColumn,
  Key,
  Route as RouteIcon,
  Settings as SettingsIcon,
  Trophy,
} from "lucide-react";

import OrgSwitcher from "@/components/OrgSwitcher";
import UserMenu from "@/components/UserMenu";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarInset,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarProvider,
  SidebarTrigger,
} from "@/components/ui/sidebar";
import {
  bootstrapUser,
  createOrganization,
  deleteOrganization,
  getOrganization,
  listOrganizations,
  type BootstrappedUser,
  type Organization,
} from "@/lib/auth";
import { CREDIT_REQUIRED_EVENT, type CreditRequiredEventDetail } from "@/lib/api";
import { identifyPostHogUser } from "@/lib/posthog";
import { signOut } from "@/lib/supabase";

export type AppContext = {
  user: BootstrappedUser;
  currentOrg: Organization;
  organizations: Organization[];
  onSwitchOrg: (organizationId: string) => Promise<void>;
  onDeleteOrg: (organizationId: string) => Promise<void>;
  onInvitationAccepted: (organization: Organization) => Promise<void>;
};

const CURRENT_ORG_KEY = "dari.currentOrgId";

function readStoredOrgId(): string | null {
  try {
    return window.localStorage.getItem(CURRENT_ORG_KEY);
  } catch {
    return null;
  }
}

function writeStoredOrgId(id: string | null): void {
  try {
    if (id) {
      window.localStorage.setItem(CURRENT_ORG_KEY, id);
    } else {
      window.localStorage.removeItem(CURRENT_ORG_KEY);
    }
  } catch {
    // ignore quota / private-mode failures
  }
}

function upsertOrganization(
  organizations: Organization[],
  organization: Organization
): Organization[] {
  if (organizations.some((item) => item.id === organization.id)) {
    return organizations.map((item) =>
      item.id === organization.id ? organization : item
    );
  }
  return [...organizations, organization];
}

type ResolvedAccount = {
  user: BootstrappedUser;
  organizations: Organization[];
  currentOrgId: string | null;
};

async function resolveBootstrappedAccount(
  user: BootstrappedUser
): Promise<ResolvedAccount> {
  if (user.access_status !== "approved") {
    return { user, organizations: [], currentOrgId: null };
  }

  let nextOrganizations = user.organizations;
  let nextOrgId = user.organizations[0]?.id ?? null;
  const stored = readStoredOrgId();
  if (stored !== null) {
    const storedOrg = user.organizations.find((o) => o.id === stored);
    if (storedOrg) {
      nextOrgId = storedOrg.id;
    } else if (user.is_admin) {
      try {
        const adminOrg = await getOrganization(stored);
        nextOrganizations = upsertOrganization(nextOrganizations, adminOrg);
        nextOrgId = adminOrg.id;
      } catch {
        writeStoredOrgId(nextOrgId);
      }
    } else {
      writeStoredOrgId(nextOrgId);
    }
  }

  return { user, organizations: nextOrganizations, currentOrgId: nextOrgId };
}

export default function AppLayout({ session }: { session: Session }) {
  const navigate = useNavigate();
  const [user, setUser] = useState<BootstrappedUser | null>(null);
  const [organizations, setOrganizations] = useState<Organization[]>([]);
  const [currentOrgId, setCurrentOrgId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshingAccess, setRefreshingAccess] = useState(false);
  const [waitlistMessage, setWaitlistMessage] = useState<string | null>(null);
  const [creditRequiredDetail, setCreditRequiredDetail] = useState<string | null>(null);

  useEffect(() => {
    const handleCreditRequired = (event: Event) => {
      const detail = (event as CustomEvent<CreditRequiredEventDetail>).detail;
      setCreditRequiredDetail(
        detail?.detail || "Your organization needs more credits before sending messages."
      );
    };
    window.addEventListener(CREDIT_REQUIRED_EVENT, handleCreditRequired);
    return () => window.removeEventListener(CREDIT_REQUIRED_EVENT, handleCreditRequired);
  }, []);

  const applyResolvedAccount = useCallback((account: ResolvedAccount) => {
    setUser(account.user);
    setOrganizations(account.organizations);
    setCurrentOrgId(account.currentOrgId);
  }, []);

  useEffect(() => {
    let cancelled = false;
    bootstrapUser()
      .then(resolveBootstrappedAccount)
      .then((account) => {
        if (cancelled) return;
        applyResolvedAccount(account);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [applyResolvedAccount]);

  const handleRefreshAccess = useCallback(async () => {
    setRefreshingAccess(true);
    setWaitlistMessage(null);
    setError(null);
    try {
      const account = await resolveBootstrappedAccount(await bootstrapUser());
      applyResolvedAccount(account);
      if (account.user.access_status !== "approved") {
        setWaitlistMessage("You're still on the waitlist.");
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setRefreshingAccess(false);
    }
  }, [applyResolvedAccount]);

  const hydrateOrganization = useCallback(
    async (organizationId: string): Promise<Organization> => {
      const existing = organizations.find((org) => org.id === organizationId);
      if (existing) return existing;
      const organization = await getOrganization(organizationId);
      setOrganizations((prev) => upsertOrganization(prev, organization));
      return organization;
    },
    [organizations]
  );

  const handleSwitchOrg = useCallback(
    async (organizationId: string) => {
      const organization = await hydrateOrganization(organizationId);
      setCurrentOrgId(organization.id);
      writeStoredOrgId(organization.id);
    },
    [hydrateOrganization]
  );

  const handleOrganizationsChanged = useCallback(async () => {
    const orgs = await listOrganizations();
    setOrganizations((prev) => {
      const current = currentOrgId
        ? prev.find((org) => org.id === currentOrgId)
        : null;
      if (current && !orgs.some((org) => org.id === current.id)) {
        return [...orgs, current];
      }
      return orgs;
    });
  }, [currentOrgId]);

  const handleCreateOrg = useCallback(
    async (name: string) => {
      const created = await createOrganization(name);
      await handleOrganizationsChanged();
      return created;
    },
    [handleOrganizationsChanged]
  );

  const handleInvitationAccepted = useCallback(
    async (organization: Organization) => {
      setOrganizations((prev) => upsertOrganization(prev, organization));
      setCurrentOrgId(organization.id);
      writeStoredOrgId(organization.id);
    },
    []
  );

  const handleDeleteOrg = useCallback(
    async (organizationId: string) => {
      await deleteOrganization(organizationId);
      const orgs = await listOrganizations();
      setOrganizations((prev) => {
        const current = currentOrgId
          ? prev.find((org) => org.id === currentOrgId)
          : null;
        if (
          current &&
          current.id !== organizationId &&
          !orgs.some((org) => org.id === current.id)
        ) {
          return [...orgs, current];
        }
        return orgs;
      });
      setCurrentOrgId((prev) => {
        if (prev !== organizationId) return prev;
        const next = orgs[0]?.id ?? null;
        writeStoredOrgId(next);
        return next;
      });
    },
    [currentOrgId]
  );

  const currentOrg = currentOrgId
    ? organizations.find((o) => o.id === currentOrgId) ?? null
    : null;

  useEffect(() => {
    if (user && currentOrg) {
      identifyPostHogUser(user, currentOrg);
    }
  }, [currentOrg, user]);

  if (error) {
    return (
      <div className="flex h-screen items-center justify-center px-6">
        <div className="max-w-md border border-destructive/50 bg-destructive/10 p-6 text-sm">
          <div className="mb-2 font-medium">Couldn't load your account</div>
          <div className="text-destructive-foreground">{error}</div>
        </div>
      </div>
    );
  }

  if (user && user.access_status !== "approved") {
    return (
      <WaitlistPage
        email={user.email}
        refreshing={refreshingAccess}
        message={waitlistMessage}
        onRefresh={handleRefreshAccess}
        onSignOut={() => signOut()}
      />
    );
  }

  if (!user || currentOrgId === null) {
    return (
      <div className="flex h-screen items-center justify-center text-muted-foreground">
        loading account…
      </div>
    );
  }

  if (!currentOrg) {
    return (
      <div className="flex h-screen items-center justify-center px-6">
        <div className="max-w-md border border-border bg-card p-6 text-sm text-muted-foreground">
          Your account has no organization. Contact support.
        </div>
      </div>
    );
  }

  const ctx: AppContext = {
    user,
    currentOrg,
    organizations,
    onSwitchOrg: handleSwitchOrg,
    onDeleteOrg: handleDeleteOrg,
    onInvitationAccepted: handleInvitationAccepted,
  };

  return (
    <SidebarProvider className="h-svh overflow-hidden">
      <Sidebar className="z-30 border-r border-border">
        <SidebarHeader className="flex h-14 shrink-0 flex-row items-center border-b border-border px-4">
          <Link
            to="/routers"
            className="flex items-center gap-2 text-sm font-medium tracking-tight"
          >
            <span className="inline-flex h-6 w-6 items-center justify-center rounded-[50%] border border-white/40">
              <img src="/dari-logo.svg" alt="" className="h-4 w-4" />
            </span>
            dari.dev
          </Link>
        </SidebarHeader>
        <SidebarContent>
          <SidebarGroup>
            <SidebarGroupLabel>Routing</SidebarGroupLabel>
            <SidebarGroupContent>
              <SidebarMenu>
                <SidebarNavItem to="/routers" label="Routers" icon={RouteIcon} />
                <SidebarNavItem to="/evals" label="Evals" icon={Trophy} />
              </SidebarMenu>
            </SidebarGroupContent>
          </SidebarGroup>
          <SidebarGroup>
            <SidebarGroupLabel>Deploy</SidebarGroupLabel>
            <SidebarGroupContent>
              <SidebarMenu>
                <SidebarNavItem to="/agents" label="Agents" icon={Bot} />
              </SidebarMenu>
            </SidebarGroupContent>
          </SidebarGroup>
          {user.is_admin ? (
            <SidebarGroup>
              <SidebarGroupLabel>Platform</SidebarGroupLabel>
              <SidebarGroupContent>
                <SidebarMenu>
                  <SidebarNavItem to="/admin" label="Admin" icon={Shield} />
                </SidebarMenu>
              </SidebarGroupContent>
            </SidebarGroup>
          ) : null}
          <SidebarGroup>
            <SidebarGroupLabel>Organization</SidebarGroupLabel>
            <SidebarGroupContent>
              <SidebarMenu>
                <SidebarNavItem to="/api-keys" label="API Keys" icon={Key} />
                <SidebarNavItem
                  to="/usage"
                  label="Usage"
                  icon={ChartNoAxesColumn}
                />
                <SidebarNavItem
                  to="/settings"
                  label="Settings"
                  icon={SettingsIcon}
                />
              </SidebarMenu>
            </SidebarGroupContent>
          </SidebarGroup>
          <SidebarGroup>
            <SidebarGroupLabel>Resources</SidebarGroupLabel>
            <SidebarGroupContent>
              <SidebarMenu>
                <SidebarExternalNavItem
                  href="https://docs.dari.dev"
                  label="Documentation"
                  icon={BookOpen}
                />
              </SidebarMenu>
            </SidebarGroupContent>
          </SidebarGroup>
        </SidebarContent>
        <SidebarFooter className="border-t border-border p-3">
          <OrgSwitcher
            organizations={organizations}
            currentOrgId={currentOrgId}
            onSwitch={handleSwitchOrg}
            onCreate={handleCreateOrg}
          />
        </SidebarFooter>
      </Sidebar>
      <SidebarInset>
        <header className="flex h-14 shrink-0 items-center justify-between border-b border-border px-6">
          <SidebarTrigger className="-ml-2" />
          <UserMenu
            email={session.user.email ?? ""}
            displayName={user.display_name}
            onSignOut={() => signOut()}
          />
        </header>
        <main className="flex-1 overflow-auto">
          <Outlet context={ctx} />
        </main>
      </SidebarInset>
      <ConfirmDialog
        open={creditRequiredDetail !== null}
        onOpenChange={(open) => {
          if (!open) setCreditRequiredDetail(null);
        }}
        title="You're out of credits"
        description={creditRequiredDetail}
        confirmLabel="Go to Usage"
        cancelLabel="Not now"
        onConfirm={() => {
          setCreditRequiredDetail(null);
          navigate("/usage");
        }}
      />
    </SidebarProvider>
  );
}

function WaitlistPage({
  email,
  refreshing,
  message,
  onRefresh,
  onSignOut,
}: {
  email: string;
  refreshing: boolean;
  message: string | null;
  onRefresh: () => void;
  onSignOut: () => void;
}) {
  return (
    <div className="flex min-h-screen items-center justify-center bg-background px-6 py-12">
      <div className="w-full max-w-lg border border-border bg-card p-8 text-sm">
        <div className="mb-6 flex items-center gap-2.5 text-sm tracking-wide">
          <span className="inline-flex h-9 w-9 items-center justify-center rounded-[50%] border border-white/40">
            <img src="/dari-logo.svg" alt="" className="h-7 w-7" />
          </span>
          <span className="text-foreground">dari.dev</span>
        </div>
        <h1 className="text-xl font-medium tracking-tight">
          You're on the waitlist
        </h1>
        <p className="mt-3 text-muted-foreground">
          Thanks for signing in as <span className="text-foreground">{email}</span>.
          We have your request, but an admin needs to approve your account before
          you can use the Dari app.
        </p>
        <p className="mt-3 text-muted-foreground">
          If someone just granted you access, check again below.
        </p>
        {message ? (
          <div className="mt-5 border border-border bg-muted/40 px-3 py-2.5 text-xs text-muted-foreground">
            {message}
          </div>
        ) : null}
        <div className="mt-6 flex flex-col gap-3 sm:flex-row">
          <button
            type="button"
            onClick={onRefresh}
            disabled={refreshing}
            className="border border-border px-4 py-2 text-foreground hover:bg-muted disabled:cursor-not-allowed disabled:opacity-60"
          >
            {refreshing ? "Checking…" : "Check access"}
          </button>
          <button
            type="button"
            onClick={onSignOut}
            className="px-4 py-2 text-muted-foreground hover:text-foreground"
          >
            Sign out
          </button>
        </div>
      </div>
    </div>
  );
}

type IconComponent = ComponentType<{ className?: string }>;

function SidebarNavItem({
  to,
  label,
  icon: Icon,
}: {
  to: string;
  label: string;
  icon?: IconComponent;
}) {
  const match = useMatch({ path: to, end: false });
  return (
    <SidebarMenuItem>
      <SidebarMenuButton
        asChild
        isActive={Boolean(match)}
        className="data-[active=true]:text-brand"
      >
        <NavLink to={to}>
          {Icon && <Icon className="h-4 w-4" />}
          <span>{label}</span>
        </NavLink>
      </SidebarMenuButton>
    </SidebarMenuItem>
  );
}

function SidebarExternalNavItem({
  href,
  label,
  icon: Icon,
}: {
  href: string;
  label: string;
  icon?: IconComponent;
}) {
  return (
    <SidebarMenuItem>
      <SidebarMenuButton asChild>
        <a href={href} target="_blank" rel="noreferrer noopener">
          {Icon && <Icon className="h-4 w-4" />}
          <span>{label}</span>
        </a>
      </SidebarMenuButton>
    </SidebarMenuItem>
  );
}
