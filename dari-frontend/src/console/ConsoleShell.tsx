import { useEffect, useState, type ComponentType, type FormEvent } from "react";
import {
  Link,
  NavLink,
  Navigate,
  Outlet,
  useMatch,
  useNavigate,
  useOutletContext,
  useParams,
} from "react-router-dom";
import type { Session } from "@supabase/supabase-js";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import {
  ArrowUpRight,
  BookOpen,
  Check,
  ChevronsUpDown,
  CreditCard,
  House,
  Menu,
  Plus,
  Settings as SettingsIcon,
  Users as UsersIcon,
  X,
} from "lucide-react";

import UserMenu from "@/components/UserMenu";
import { Button } from "@/components/ui/button";
import {
  DIALOG_CONTENT_CLASS,
  DIALOG_OVERLAY_CLASS,
} from "@/components/ui/dialog-classes";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Sheet, SheetContent, SheetTitle } from "@/components/ui/sheet";
import { useIsMobile } from "@/hooks/use-mobile";
import { APP_URL } from "@/lib/env";
import { listLinkApps, type LinkRegisteredApp } from "@/lib/link";
import { signOut } from "@/lib/supabase";
import { cn, errorMessage } from "@/lib/utils";
import { ErrorNotice, Loading } from "@/console/parts";
import type { AppContext } from "@/routes/AppLayout";

// The console of the current organization: its live projects (Dari Link apps).
export type ConsoleContext = AppContext & {
  projects: LinkRegisteredApp[];
  onProjectCreated: (project: LinkRegisteredApp) => void;
  onProjectUpdated: (project: LinkRegisteredApp) => void;
  onProjectDeleted: (clientId: string) => void;
};

export type ProjectContext = ConsoleContext & { project: LinkRegisteredApp };

export const useConsole = () => useOutletContext<ConsoleContext>();
export const useProject = () => useOutletContext<ProjectContext>();

export function projectType(project: LinkRegisteredApp): string {
  return project.confidential ? "Server" : "Browser Or Native";
}

const LAST_PROJECT_KEY = "dari.console.lastProject";

function lastProject(organizationId: string): string | null {
  try {
    return window.localStorage.getItem(`${LAST_PROJECT_KEY}.${organizationId}`);
  } catch {
    return null;
  }
}

function rememberProject(organizationId: string, clientId: string): void {
  try {
    window.localStorage.setItem(`${LAST_PROJECT_KEY}.${organizationId}`, clientId);
  } catch {
    // Private mode: the console opens the newest project instead.
  }
}

/**
 * The console's frame: the organization and project pickers along the top,
 * and the project's pages and the docs down the side. On a phone the side
 * opens from a menu button, and the page scrolls as a whole.
 */
export function ConsoleShell({ session, ctx }: { session: Session; ctx: AppContext }) {
  const organizationId = ctx.currentOrg.id;
  const canManage = ctx.currentOrg.role !== "member";
  const [projects, setProjects] = useState<LinkRegisteredApp[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  // The menu is the phone's sidebar: past the breakpoint, as when a phone
  // turns sideways, it closes and the real sidebar shows.
  const isMobile = useIsMobile();
  useEffect(() => {
    if (!isMobile) setMenuOpen(false);
  }, [isMobile]);
  const match = useMatch("/projects/:clientId/*");
  const clientId = match?.params.clientId ?? null;

  useEffect(() => {
    setProjects(null);
    setError(null);
    if (!canManage) return;
    let cancelled = false;
    listLinkApps(organizationId).then(
      (apps) => {
        // A deleted project is gone from the console.
        if (!cancelled) setProjects(apps.filter((app) => app.disabled_at === null));
      },
      (reason: unknown) => {
        if (!cancelled) setError(errorMessage(reason));
      },
    );
    return () => {
      cancelled = true;
    };
  }, [organizationId, canManage]);

  const project = projects?.find((app) => app.client_id === clientId) ?? null;
  useEffect(() => {
    if (project) rememberProject(organizationId, project.client_id);
  }, [organizationId, project]);

  const consoleCtx: ConsoleContext | null = projects
    ? {
        ...ctx,
        projects,
        onProjectCreated: (created) =>
          setProjects((current) => [...(current ?? []), { ...created, client_secret: null }]),
        onProjectUpdated: (updated) =>
          setProjects((current) =>
            (current ?? []).map((app) =>
              app.client_id === updated.client_id ? { ...updated, client_secret: null } : app,
            ),
          ),
        onProjectDeleted: (deleted) =>
          setProjects((current) =>
            (current ?? []).filter((app) => app.client_id !== deleted),
          ),
      }
    : null;

  return (
    <div className="flex min-h-svh flex-col md:h-svh md:overflow-hidden">
      <header className="sticky top-0 z-20 flex h-12 shrink-0 items-center gap-1 border-b border-border bg-background px-3 sm:px-4">
        <button
          type="button"
          aria-label="Open Menu"
          onClick={() => setMenuOpen(true)}
          className="-ml-1 inline-flex size-8 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring md:hidden"
        >
          <Menu className="size-4" aria-hidden="true" />
        </button>
        <Link to="/" aria-label="Console Home" className="mr-1 shrink-0 rounded-md p-1 hover:bg-accent">
          <img src="/logo-mark.svg" alt="" width={22} height={22} />
        </Link>
        <Slash />
        <OrganizationPicker ctx={ctx} />
        {projects ? (
          <>
            <Slash />
            <ProjectPicker projects={projects} current={project} />
          </>
        ) : null}
        <div className="ml-auto shrink-0">
          <UserMenu
            email={session.user.email ?? ""}
            displayName={ctx.user.display_name}
            onSignOut={() => signOut()}
          />
        </div>
      </header>
      <div className="flex min-h-0 flex-1">
        <nav
          aria-label="Console"
          className="hidden w-52 shrink-0 flex-col justify-between border-r border-border p-2 md:flex"
        >
          <ConsoleNav clientId={project?.client_id ?? null} />
        </nav>
        <Sheet open={menuOpen} onOpenChange={setMenuOpen}>
          <SheetContent
            side="left"
            aria-describedby={undefined}
            className="flex w-64 flex-col p-0"
          >
            <div className="flex h-12 shrink-0 items-center gap-2.5 border-b border-border px-4">
              <img src="/logo-mark.svg" alt="" width={22} height={22} />
              <SheetTitle className="text-sm font-medium tracking-normal">Console</SheetTitle>
            </div>
            <nav aria-label="Console" className="flex flex-1 flex-col justify-between p-2">
              <ConsoleNav
                clientId={project?.client_id ?? null}
                onNavigate={() => setMenuOpen(false)}
              />
            </nav>
          </SheetContent>
        </Sheet>
        <main className="min-w-0 flex-1 md:overflow-auto">
          {!canManage ? (
            <Centered>
              <div className="border border-border bg-card p-4">
                <h1 className="text-sm font-medium">Owners And Admins Only</h1>
                <p className="mt-1 text-sm text-muted-foreground">
                  Ask an owner or admin of {ctx.currentOrg.name} for access, or
                  switch organizations above.
                </p>
              </div>
            </Centered>
          ) : error ? (
            <Centered>
              <ErrorNotice>{error}</ErrorNotice>
            </Centered>
          ) : consoleCtx ? (
            <Outlet context={consoleCtx} />
          ) : (
            <Centered>
              <Loading />
            </Centered>
          )}
        </main>
      </div>
    </div>
  );
}

function Centered({ children }: { children: React.ReactNode }) {
  return <div className="mx-auto w-full max-w-md px-4 py-16 sm:px-6">{children}</div>;
}

function Slash() {
  return (
    <span aria-hidden="true" className="shrink-0 px-0.5 text-faint">
      /
    </span>
  );
}

const pickerTrigger =
  "inline-flex h-8 min-w-0 items-center gap-2 rounded-md px-2 text-sm outline-none transition-colors hover:bg-accent focus-visible:ring-1 focus-visible:ring-ring data-[state=open]:bg-accent";

function OrganizationPicker({ ctx }: { ctx: AppContext }) {
  const navigate = useNavigate();
  const [creating, setCreating] = useState(false);
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger className={pickerTrigger} aria-label="Organization">
          <span className="max-w-[7rem] truncate sm:max-w-[16rem]">
            {ctx.currentOrg.name}
          </span>
          <ChevronsUpDown className="size-3.5 shrink-0 text-faint" aria-hidden="true" />
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="w-64">
          <div className="px-2 py-1.5 text-xs text-faint">Organizations</div>
          <div className="max-h-72 overflow-auto">
            {ctx.organizations.map((org) => (
              <DropdownMenuItem
                key={org.id}
                onSelect={async () => {
                  if (org.id === ctx.currentOrg.id) return;
                  await ctx.onSwitchOrg(org.id);
                  navigate("/");
                }}
              >
                <span className="min-w-0 flex-1 truncate">{org.name}</span>
                {org.id === ctx.currentOrg.id ? (
                  <Check className="size-4 shrink-0" aria-hidden="true" />
                ) : null}
              </DropdownMenuItem>
            ))}
          </div>
          <DropdownMenuSeparator />
          <DropdownMenuItem
            className="text-muted-foreground"
            onSelect={() => setCreating(true)}
          >
            <Plus className="size-4" aria-hidden="true" />
            New Organization
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <NewOrganizationDialog
        open={creating}
        onOpenChange={setCreating}
        onCreate={async (name) => {
          const created = await ctx.onCreateOrg(name);
          await ctx.onSwitchOrg(created.id);
          navigate("/");
        }}
      />
    </>
  );
}

function ProjectPicker({
  projects,
  current,
}: {
  projects: LinkRegisteredApp[];
  current: LinkRegisteredApp | null;
}) {
  const navigate = useNavigate();
  return (
    <DropdownMenu>
      <DropdownMenuTrigger className={pickerTrigger} aria-label="Project">
        <span
          className={cn(
            "max-w-[7rem] truncate sm:max-w-[16rem]",
            !current && "text-muted-foreground",
          )}
        >
          {current?.name ?? "Select Project"}
        </span>
        {current ? (
          <span className="hidden h-5 items-center rounded-sm border border-border px-1.5 text-[11px] text-muted-foreground sm:inline-flex">
            {projectType(current)}
          </span>
        ) : null}
        <ChevronsUpDown className="size-3.5 shrink-0 text-faint" aria-hidden="true" />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-72">
        <div className="px-2 py-1.5 text-xs text-faint">Projects</div>
        <div className="max-h-72 overflow-auto">
          {projects.length === 0 ? (
            <div className="px-2 py-1.5 text-sm text-muted-foreground">
              No projects yet
            </div>
          ) : (
            projects.map((project) => (
              <DropdownMenuItem
                key={project.client_id}
                onSelect={() => navigate(`/projects/${project.client_id}`)}
              >
                <span className="min-w-0 flex-1 truncate">{project.name}</span>
                <span className="shrink-0 text-xs text-faint">
                  {projectType(project)}
                </span>
                <Check
                  className={cn(
                    "size-4 shrink-0",
                    project.client_id !== current?.client_id && "invisible",
                  )}
                  aria-hidden="true"
                />
              </DropdownMenuItem>
            ))
          )}
        </div>
        <DropdownMenuSeparator />
        <DropdownMenuItem
          className="text-muted-foreground"
          onSelect={() => navigate("/new")}
        >
          <Plus className="size-4" aria-hidden="true" />
          New Project
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function NewOrganizationDialog({
  open,
  onOpenChange,
  onCreate,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onCreate: (name: string) => Promise<void>;
}) {
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await onCreate(name.trim());
      setName("");
      onOpenChange(false);
    } catch (reason) {
      setError(errorMessage(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={DIALOG_OVERLAY_CLASS} />
        <DialogPrimitive.Content className={cn(DIALOG_CONTENT_CLASS, "max-w-md")}>
          <form onSubmit={submit}>
            <div className="flex items-center justify-between gap-4">
              <DialogPrimitive.Title className="text-base font-medium">
                New Organization
              </DialogPrimitive.Title>
              <DialogPrimitive.Close asChild>
                <button
                  type="button"
                  aria-label="Close"
                  className="-my-1 -mr-2 inline-flex size-8 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                >
                  <X className="size-4" aria-hidden="true" />
                </button>
              </DialogPrimitive.Close>
            </div>
            <label className="mt-4 block space-y-1.5">
              <span className="text-xs text-faint">Name</span>
              <Input
                autoFocus
                value={name}
                maxLength={100}
                disabled={busy}
                onChange={(event) => setName(event.target.value)}
                placeholder="Acme"
              />
            </label>
            {error ? (
              <div className="mt-4">
                <ErrorNotice>{error}</ErrorNotice>
              </div>
            ) : null}
            <div className="mt-6 flex justify-end gap-2">
              <DialogPrimitive.Close asChild>
                <Button type="button" variant="outline" size="sm" disabled={busy}>
                  Cancel
                </Button>
              </DialogPrimitive.Close>
              <Button type="submit" size="sm" disabled={busy || !name.trim()}>
                {busy ? "Creating…" : "Create Organization"}
              </Button>
            </div>
          </form>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

type IconComponent = ComponentType<{ className?: string }>;

const navItem =
  "flex h-8 items-center gap-2.5 rounded-md px-2 text-sm text-muted-foreground transition-colors hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring";

// The project's pages, then the docs and the app: the sidebar, or the menu
// on a phone, which `onNavigate` closes.
function ConsoleNav({
  clientId,
  onNavigate,
}: {
  clientId: string | null;
  onNavigate?: () => void;
}) {
  const base = `/projects/${clientId}`;
  const items: { to: string; label: string; icon: IconComponent; end?: boolean }[] =
    clientId
      ? [
          { to: base, label: "Overview", icon: House, end: true },
          { to: `${base}/users`, label: "Users", icon: UsersIcon },
          { to: `${base}/settings`, label: "Settings", icon: SettingsIcon },
          // The organization's, shown in each of its projects.
          { to: `${base}/billing`, label: "Billing", icon: CreditCard },
        ]
      : [];
  const links = [
    { href: "https://docs.dari.dev/link/overview", label: "Documentation", icon: BookOpen },
    ...(APP_URL ? [{ href: APP_URL, label: "Dari App", icon: ArrowUpRight }] : []),
  ];
  return (
    <>
      <ul className="flex flex-col gap-0.5">
        {clientId ? (
          <li
            aria-hidden="true"
            className="px-2 pb-1 pt-1.5 text-xs font-medium text-sage"
          >
            Project
          </li>
        ) : null}
        {items.map(({ to, label, icon: Icon, end }) => (
          <li key={to}>
            <NavLink
              to={to}
              end={end}
              onClick={onNavigate}
              className={({ isActive }) =>
                cn(
                  navItem,
                  isActive &&
                    "bg-accent font-medium text-foreground [&>svg]:text-brand",
                )
              }
            >
              <Icon className="size-4 shrink-0 text-faint" />
              {label}
            </NavLink>
          </li>
        ))}
      </ul>
      <ul className="flex flex-col gap-0.5">
        {links.map(({ href, label, icon: Icon }) => (
          <li key={label}>
            <a
              href={href}
              target="_blank"
              rel="noreferrer noopener"
              onClick={onNavigate}
              className={navItem}
            >
              <Icon className="size-4 shrink-0 text-faint" aria-hidden="true" />
              {label}
            </a>
          </li>
        ))}
      </ul>
    </>
  );
}

// The console's home: the project last opened in this organization, else the
// newest, else a new one.
export function ConsoleHome() {
  const { projects, currentOrg } = useConsole();
  const remembered = lastProject(currentOrg.id);
  const project =
    projects.find((app) => app.client_id === remembered) ?? projects.at(-1);
  return (
    <Navigate to={project ? `/projects/${project.client_id}` : "/new"} replace />
  );
}

// A project's pages, once the project is one of the organization's live ones.
export function ProjectLayout() {
  const ctx = useConsole();
  const { clientId } = useParams();
  const project = ctx.projects.find((app) => app.client_id === clientId);
  if (!project) return <Navigate to="/" replace />;
  return (
    <div key={project.client_id} className="mx-auto w-full max-w-6xl px-4 py-5 sm:px-6 sm:py-6">
      <Outlet context={{ ...ctx, project } satisfies ProjectContext} />
    </div>
  );
}
