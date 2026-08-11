import { useCallback, useEffect, useState, type ComponentType } from "react";
import {
  Link,
  NavLink,
  Outlet,
  useLocation,
  useMatch,
  useNavigate,
} from "react-router-dom";
import type { Session } from "@supabase/supabase-js";
import { toast } from "sonner";
import {
  BookOpen,
  Building2,
  ChartNoAxesColumn,
  ChartSpline,
  Cpu,
  Key,
  Lock,
  PanelsTopLeft,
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
  updateOrganization,
  type BootstrappedUser,
  type Organization,
} from "@/lib/auth";
import { CREDIT_REQUIRED_EVENT, type CreditRequiredEventDetail } from "@/lib/api";
import { identifyPostHogUser } from "@/lib/posthog";
import { canViewOrganizationActivity } from "@/lib/organizationRoles";
import { signOut } from "@/lib/supabase";
import { cn, errorMessage } from "@/lib/utils";

export type AppContext = {
  user: BootstrappedUser;
  currentOrg: Organization;
  organizations: Organization[];
  onSwitchOrg: (organizationId: string) => Promise<void>;
  onRenameOrg: (organizationId: string, name: string) => Promise<Organization>;
  onDeleteOrg: (organizationId: string) => Promise<void>;
  onInvitationAccepted: (organization: Organization) => Promise<void>;
  onCurrentUserRoleChanged: (
    organizationId: string,
    role: Organization["role"]
  ) => void;
  routerListRevision: number;
  onRouterCreated: (
    organizationId: string,
    organizationName: string,
    routerName: string,
  ) => void;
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
  const location = useLocation();
  const [user, setUser] = useState<BootstrappedUser | null>(null);
  const [organizations, setOrganizations] = useState<Organization[]>([]);
  const [currentOrgId, setCurrentOrgId] = useState<string | null>(null);
  const [routerListRevisions, setRouterListRevisions] = useState<
    Record<string, number>
  >({});
  const [error, setError] = useState<string | null>(null);
  const [creditRequiredDetail, setCreditRequiredDetail] = useState<string | null>(null);

  useEffect(() => {
    const handleCreditRequired = (event: Event) => {
      const detail = (event as CustomEvent<CreditRequiredEventDetail>).detail;
      setCreditRequiredDetail(
        detail?.detail || "Your organization needs more credits before sending requests."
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
        if (!cancelled) setError(errorMessage(e));
      });
    return () => {
      cancelled = true;
    };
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

  const handleRenameOrg = useCallback(
    async (organizationId: string, name: string) => {
      const updated = await updateOrganization(organizationId, name);
      setOrganizations((current) => upsertOrganization(current, updated));
      return updated;
    },
    []
  );

  const handleRouterCreated = useCallback(
    (organizationId: string, organizationName: string, routerName: string) => {
      setRouterListRevisions((current) => ({
        ...current,
        [organizationId]: (current[organizationId] ?? 0) + 1,
      }));
      toast.success("Router Created", {
        description: `${routerName} was created in ${organizationName}.`,
      });
    },
    [],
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

  const handleCurrentUserRoleChanged = useCallback(
    (organizationId: string, role: Organization["role"]) => {
      setOrganizations((current) => {
        const organization = current.find(
          (item) => item.id === organizationId
        );
        if (!organization || organization.role === role) return current;
        return current.map((item) =>
          item.id === organizationId ? { ...item, role } : item
        );
      });
    },
    []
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
          <div className="mb-2 font-medium">Couldn't Load Your Account</div>
          <div className="text-destructive-foreground">{error}</div>
        </div>
      </div>
    );
  }

  if (!user || currentOrgId === null) {
    return (
      <div className="flex h-screen items-center justify-center text-muted-foreground">
        Loading Account…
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
    onRenameOrg: handleRenameOrg,
    onDeleteOrg: handleDeleteOrg,
    onInvitationAccepted: handleInvitationAccepted,
    onCurrentUserRoleChanged: handleCurrentUserRoleChanged,
    routerListRevision: routerListRevisions[currentOrg.id] ?? 0,
    onRouterCreated: handleRouterCreated,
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
                <SidebarNavItem
                  to="/models"
                  label="Models"
                  icon={Cpu}
                />
                <SidebarNavItem to="/evals" label="Evals" icon={Trophy} />
                {canViewOrganizationActivity(currentOrg.role) ? (
                  <SidebarNavItem
                    to="/activity"
                    label="Activity"
                    icon={ChartSpline}
                  />
                ) : null}
              </SidebarMenu>
            </SidebarGroupContent>
          </SidebarGroup>
          {user.is_admin ? (
            <SidebarGroup>
              <SidebarGroupLabel>Admin</SidebarGroupLabel>
              <SidebarGroupContent>
                <SidebarMenu>
                  <SidebarNavItem
                    to="/admin/organizations"
                    label="Organizations"
                    icon={Building2}
                  />
                  <SidebarNavItem
                    to="/admin/router-templates"
                    label="Router Templates"
                    icon={PanelsTopLeft}
                  />
                </SidebarMenu>
              </SidebarGroupContent>
            </SidebarGroup>
          ) : null}
          <SidebarGroup>
            <SidebarGroupLabel>Organization</SidebarGroupLabel>
            <SidebarGroupContent>
              <SidebarMenu>
                <SidebarNavItem to="/api-keys" label="API Keys" icon={Key} />
                <SidebarNavItem to="/credentials" label="Credentials" icon={Lock} />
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
        <main
          className={cn(
            "flex-1 overflow-auto",
            location.pathname.startsWith("/activity") &&
              "[scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
          )}
        >
          <Outlet context={ctx} />
        </main>
      </SidebarInset>
      <ConfirmDialog
        open={creditRequiredDetail !== null}
        onOpenChange={(open) => {
          if (!open) setCreditRequiredDetail(null);
        }}
        title="You're Out Of Credits"
        description={creditRequiredDetail}
        confirmLabel="Go To Usage"
        cancelLabel="Not Now"
        onConfirm={() => {
          setCreditRequiredDetail(null);
          navigate("/usage");
        }}
      />
    </SidebarProvider>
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
