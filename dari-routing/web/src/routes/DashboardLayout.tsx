import type { ComponentType } from "react";
import type { Session } from "@supabase/supabase-js";
import { BookOpen, Key, ListFilter, RadioTower } from "lucide-react";
import { Link, NavLink, Outlet, useMatch } from "react-router-dom";

import UserMenu from "@/components/UserMenu";
import {
  Sidebar,
  SidebarContent,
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
import { signOut } from "@/lib/supabase";
import { displayNameFromSession } from "@/lib/user";

export default function DashboardLayout({ session }: { session: Session }) {
  return (
    <SidebarProvider className="h-svh overflow-hidden">
      <Sidebar className="z-30 border-r border-border">
        <SidebarHeader className="flex h-14 shrink-0 flex-row items-center border-b border-border px-4">
          <Link
            to="/"
            className="flex items-center gap-2 text-sm font-medium tracking-tight"
          >
            <span className="inline-flex h-6 w-6 items-center justify-center rounded-[50%] border border-white/40">
              <img src="/dari-logo.svg" alt="" className="h-4 w-4" />
            </span>
            routing.dari.dev
          </Link>
        </SidebarHeader>
        <SidebarContent>
          <SidebarGroup>
            <SidebarGroupLabel>Routing</SidebarGroupLabel>
            <SidebarGroupContent>
              <SidebarMenu>
                <SidebarNavItem to="/" label="API Keys" icon={Key} />
                <SidebarNavItem to="/logs" label="Executions" icon={ListFilter} />
                <SidebarNavItem to="/models" label="Models" icon={RadioTower} />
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
      </Sidebar>
      <SidebarInset>
        <header className="flex h-14 shrink-0 items-center justify-between border-b border-border px-6">
          <SidebarTrigger className="-ml-2" />
          <UserMenu
            email={session.user.email ?? ""}
            displayName={displayNameFromSession(session)}
            onSignOut={() => signOut()}
          />
        </header>
        <main className="flex-1 overflow-auto">
          <Outlet context={{ session }} />
        </main>
      </SidebarInset>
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
  icon: IconComponent;
}) {
  const match = useMatch({ path: to, end: to === "/" });
  return (
    <SidebarMenuItem>
      <SidebarMenuButton
        asChild
        isActive={Boolean(match)}
        className="data-[active=true]:text-brand"
      >
        <NavLink to={to}>
          <Icon className="h-4 w-4" />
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
  icon: IconComponent;
}) {
  return (
    <SidebarMenuItem>
      <SidebarMenuButton asChild>
        <a href={href} target="_blank" rel="noreferrer noopener">
          <Icon className="h-4 w-4" />
          <span>{label}</span>
        </a>
      </SidebarMenuButton>
    </SidebarMenuItem>
  );
}
