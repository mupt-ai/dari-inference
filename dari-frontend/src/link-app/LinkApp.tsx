import type { ReactNode } from "react";
import { Navigate, Route, useMatch, useNavigate } from "react-router-dom";
import type { Session } from "@supabase/supabase-js";
import { ArrowLeft, KeyRound, LogOut } from "lucide-react";

import {
  GrantNavRow,
  GrantPane,
  LinkNavRow,
  NO_APPS,
  useLinkGrants,
} from "@/components/LinkGrants";
import { LinkAlert, LinkQuietButton, LinkTile } from "@/components/link-ui";
import { PersonalPlans } from "@/components/PersonalPlans";
import { signOut } from "@/lib/supabase";
import { cn } from "@/lib/utils";
import { AccountGate } from "@/routes/AppLayout";
import { AuthRoutes } from "@/routes/AuthRoutes";
import LinkSignIn from "@/routes/LinkSignIn";

/**
 * Dari for people using it (link.dari.dev): not the developer app but Dari
 * Link's own little page, on the same account. The apps they connected down
 * the side, and their plans and keys; the one picked beside them. No
 * organizations, routers, or activity.
 */
export default function LinkApp() {
  return (
    <AuthRoutes phoneFirst>
      {(session) => (
        <>
          <Route path="/link/sign-in" element={<LinkSignIn />} />
          {/* Signing in makes the account and its personal organization. */}
          <Route
            element={
              <AccountGate personal>
                {() => <Connections session={session} />}
              </AccountGate>
            }
          >
            <Route index element={null} />
            <Route path="/apps/:grantId" element={null} />
            <Route path="/plans" element={null} />
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        </>
      )}
    </AuthRoutes>
  );
}

const PLANS = "plans";

function Connections({ session }: { session: Session }) {
  const navigate = useNavigate();
  const appMatch = useMatch("/apps/:grantId");
  const plansMatch = useMatch("/plans");
  const { grants, plans, error, saved, revoked } = useLinkGrants("apps");

  const listed = grants ?? [];
  // On a phone the side is a page of its own; on a wide screen the first app,
  // or the plans when there is none, opens beside it.
  const picked = plansMatch ? PLANS : (appMatch?.params.grantId ?? null);
  const shown = picked ?? listed[0]?.id ?? (grants === null ? null : PLANS);
  const grant = listed.find((item) => item.id === shown);

  return (
    <main className="flex min-h-svh bg-card sm:items-center sm:justify-center sm:bg-background sm:p-6">
      <section className="flex w-full flex-col overflow-hidden bg-card sm:h-[620px] sm:max-h-[calc(100svh-48px)] sm:w-full sm:max-w-[860px] sm:rounded-lg sm:border sm:border-border sm:shadow-2xl sm:shadow-black/50">
        <header className="flex h-[52px] shrink-0 items-center justify-center border-b border-border">
          <img src="/logo-mark.svg" alt="Dari" className="size-6" />
        </header>
        <div className="flex min-h-0 flex-1">
          <nav
            aria-label="Connected Apps"
            className={cn(
              "flex min-w-0 flex-1 flex-col overflow-y-auto px-3 pb-4 pt-7 md:w-[280px] md:flex-none md:border-r md:border-border",
              picked !== null && "hidden md:flex",
            )}
          >
            {/* A list's rows have their own padding; a sentence sits close. */}
            <h1
              className={cn(
                "mx-3 text-xl font-[550] leading-snug tracking-[-0.02em]",
                grants !== null && listed.length === 0 ? "mb-2.5" : "mb-5",
              )}
            >
              Connected Apps
            </h1>
            {grants === null && !error ? (
              <p className="mx-3 text-sm text-muted-foreground">Loading…</p>
            ) : listed.length === 0 ? (
              <p className="mx-3 mb-1 text-[13px] leading-snug text-muted-foreground/80">
                {NO_APPS}
              </p>
            ) : (
              listed.map((item) => (
                <GrantNavRow
                  key={item.id}
                  grant={item}
                  current={item.id === shown}
                  onSelect={() => navigate(`/apps/${item.id}`)}
                />
              ))
            )}
            <hr className="mx-3 my-2 border-border" />
            <LinkNavRow
              current={shown === PLANS}
              onSelect={() => navigate("/plans")}
              tile={
                <LinkTile>
                  <KeyRound />
                </LinkTile>
              }
              title="Your Plans And Keys"
              detail={`${plans.length} connected`}
            />
            <div className="mt-auto flex items-center justify-between gap-3 px-3 pt-6">
              <small className="min-w-0 truncate text-xs text-faint">
                {session.user.email || session.user.phone}
              </small>
              <LinkQuietButton icon={LogOut} onClick={() => void signOut()}>
                Sign Out
              </LinkQuietButton>
            </div>
          </nav>
          <div
            className={cn(
              "min-w-0 flex-1 flex-col",
              picked === null ? "hidden md:flex" : "flex",
            )}
          >
            {error ? (
              <Pane>
                <LinkAlert>{error}</LinkAlert>
              </Pane>
            ) : shown === PLANS ? (
              <Pane>
                <PersonalPlans title="Your Plans And Keys" />
              </Pane>
            ) : grant ? (
              <>
                <Back />
                <GrantPane
                  key={grant.id}
                  grant={grant}
                  kind="apps"
                  plans={plans}
                  onSaved={saved}
                  onRevoked={() => {
                    revoked(grant.id);
                    navigate("/", { replace: true });
                  }}
                />
              </>
            ) : picked !== null ? (
              // Still loading, or the app is gone: the way back stays.
              <Back />
            ) : null}
          </div>
        </div>
      </section>
    </main>
  );
}

function Pane({ children }: { children: ReactNode }) {
  return (
    <>
      <Back />
      <div className="min-h-0 flex-1 overflow-y-auto px-6 pb-4 pt-7">
        {children}
      </div>
    </>
  );
}

// Back to the side, on a phone, where it is a page of its own.
function Back() {
  const navigate = useNavigate();
  return (
    <div className="px-3 pt-2.5 md:hidden">
      <button
        type="button"
        aria-label="Back"
        onClick={() => navigate("/")}
        className="inline-flex size-8 items-center justify-center rounded-md text-muted-foreground hover:bg-foreground/[0.06] hover:text-foreground"
      >
        <ArrowLeft className="size-4" aria-hidden="true" />
      </button>
    </div>
  );
}
