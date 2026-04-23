import { useCallback, useEffect, useState } from "react";
import { Link, NavLink, Outlet, useMatch } from "react-router-dom";
import type { Session } from "@supabase/supabase-js";

import OrgSwitcher from "@/components/OrgSwitcher";
import UserMenu from "@/components/UserMenu";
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
  listOrganizations,
  type BootstrappedUser,
  type Organization,
} from "@/lib/auth";
import { signOut } from "@/lib/supabase";

export type AppContext = {
  user: BootstrappedUser;
  currentOrg: Organization;
  organizations: Organization[];
  onSwitchOrg: (organizationId: string) => void;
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

export default function AppLayout({ session }: { session: Session }) {
  const [user, setUser] = useState<BootstrappedUser | null>(null);
  const [organizations, setOrganizations] = useState<Organization[]>([]);
  const [currentOrgId, setCurrentOrgId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    bootstrapUser()
      .then((u) => {
        if (cancelled) return;
        setUser(u);
        setOrganizations(u.organizations);
        const stored = readStoredOrgId();
        const hasStored =
          stored !== null && u.organizations.some((o) => o.id === stored);
        setCurrentOrgId(hasStored ? stored : u.organizations[0]?.id ?? null);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const handleSwitchOrg = useCallback((organizationId: string) => {
    setCurrentOrgId(organizationId);
    writeStoredOrgId(organizationId);
  }, []);

  const handleOrganizationsChanged = useCallback(async () => {
    const orgs = await listOrganizations();
    setOrganizations(orgs);
  }, []);

  const handleCreateOrg = useCallback(
    async (name: string) => {
      const created = await createOrganization(name);
      await handleOrganizationsChanged();
      return created;
    },
    [handleOrganizationsChanged]
  );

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

  if (!user || currentOrgId === null) {
    return (
      <div className="flex h-screen items-center justify-center text-muted-foreground">
        loading account…
      </div>
    );
  }

  const currentOrg = organizations.find((o) => o.id === currentOrgId);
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
  };

  return (
    <SidebarProvider>
      <Sidebar className="border-r border-border">
        <SidebarHeader className="flex h-14 shrink-0 flex-row items-center border-b border-border px-4">
          <Link
            to="/agents"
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
            <SidebarGroupLabel>Dashboard</SidebarGroupLabel>
            <SidebarGroupContent>
              <SidebarMenu>
                <SidebarNavItem to="/agents" label="Agents" />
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
        <header className="flex h-14 shrink-0 items-center justify-between border-b border-border px-4">
          <SidebarTrigger />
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
    </SidebarProvider>
  );
}

function SidebarNavItem({ to, label }: { to: string; label: string }) {
  const match = useMatch({ path: to, end: false });
  return (
    <SidebarMenuItem>
      <SidebarMenuButton asChild isActive={Boolean(match)}>
        <NavLink to={to}>{label}</NavLink>
      </SidebarMenuButton>
    </SidebarMenuItem>
  );
}
