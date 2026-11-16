import { Navigate, Route, useOutletContext } from "react-router-dom";
import {
  ArrowUpRight,
  BookOpen,
  LayoutGrid,
  Rocket,
  Users as UsersIcon,
} from "lucide-react";

import { LinkApps } from "@/components/LinkApps";

import {
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarMenu,
} from "@/components/ui/sidebar";
import Overview from "@/console/Overview";
import Users from "@/console/Users";
import { APP_URL } from "@/lib/env";
import {
  AccountLayout,
  SidebarExternalNavItem,
  SidebarNavItem,
  type AppContext,
} from "@/routes/AppLayout";
import { AuthRoutes } from "@/routes/AuthRoutes";

/**
 * The developer console, for developers building on Dari Link: how to add
 * Connect with Dari, the apps they registered, and the users who connected.
 */
export default function ConsoleApp() {
  return (
    <AuthRoutes>
      {(session) => (
        <Route
          element={
            <AccountLayout
              session={session}
              home="/overview"
              product="Console"
              nav={() => <ConsoleNav />}
            />
          }
        >
          <Route index element={<Navigate to="/overview" replace />} />
          <Route path="/overview" element={<Overview />} />
          <Route path="/apps" element={<Apps />} />
          <Route path="/users" element={<Users />} />
          <Route path="*" element={<Navigate to="/overview" replace />} />
        </Route>
      )}
    </AuthRoutes>
  );
}

function ConsoleNav() {
  return (
    <>
      <SidebarGroup>
        <SidebarGroupLabel>Build</SidebarGroupLabel>
        <SidebarGroupContent>
          <SidebarMenu>
            <SidebarNavItem to="/overview" label="Overview" icon={Rocket} />
            <SidebarNavItem to="/apps" label="Apps" icon={LayoutGrid} />
            <SidebarNavItem to="/users" label="Users" icon={UsersIcon} />
          </SidebarMenu>
        </SidebarGroupContent>
      </SidebarGroup>
      <SidebarGroup>
        <SidebarGroupLabel>Resources</SidebarGroupLabel>
        <SidebarGroupContent>
          <SidebarMenu>
            <SidebarExternalNavItem
              href="https://docs.dari.dev/link/overview"
              label="Documentation"
              icon={BookOpen}
            />
            {APP_URL ? (
              <SidebarExternalNavItem
                href={APP_URL}
                label="Dari App"
                icon={ArrowUpRight}
              />
            ) : null}
          </SidebarMenu>
        </SidebarGroupContent>
      </SidebarGroup>
    </>
  );
}

function Apps() {
  const { currentOrg } = useOutletContext<AppContext>();
  return (
    <div className="px-6 py-6">
      <h1 className="mb-6 text-xl font-medium">Apps</h1>
      <LinkApps
        organizationId={currentOrg.id}
        canManage={currentOrg.role !== "member"}
      />
    </div>
  );
}
