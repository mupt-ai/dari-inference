import { useEffect, type ReactNode } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import type { Session } from "@supabase/supabase-js";

import { loginPath, useAuthState } from "@/lib/auth";
import { capturePostHogPageView, resetPostHog } from "@/lib/posthog";
import AuthCallback from "@/routes/AuthCallback";
import LinkSignOut from "@/routes/LinkSignOut";
import Login from "@/routes/Login";

/**
 * The routes of a Dari app: sign-in and its callback, then the caller's routes
 * for whoever is signed in. Anyone else is sent to sign in and brought back.
 */
export function AuthRoutes({
  children,
  phoneFirst = false,
}: {
  children: (session: Session) => ReactNode;
  /** Sign-in leads with a phone number, as for people using Dari. */
  phoneFirst?: boolean;
}) {
  const location = useLocation();
  const auth = useAuthState();

  useEffect(() => {
    if (auth.status === "signed_out") {
      resetPostHog();
    }
  }, [auth.status]);

  useEffect(() => {
    capturePostHogPageView();
  }, [location.pathname, location.search, location.hash]);

  if (auth.status === "loading") {
    return (
      <div className="flex h-screen items-center justify-center text-muted-foreground">
        Loading…
      </div>
    );
  }

  if (auth.status === "error") {
    if (location.pathname === "/login") {
      return <Login phoneFirst={phoneFirst} />;
    }
    if (location.pathname === "/auth/callback") {
      return <AuthCallback />;
    }
    if (location.pathname === "/link/sign-out") {
      return <LinkSignOut />;
    }

    return (
      <div className="flex h-screen items-center justify-center bg-background px-6">
        <div className="max-w-md border border-border bg-card p-6 text-sm">
          <h1 className="mb-2 text-base font-medium text-foreground">
            Could Not Load Authentication
          </h1>
          <p className="mb-4 text-muted-foreground">{auth.message}</p>
          <button
            type="button"
            onClick={auth.retry}
            className="rounded-md border border-input px-3 py-1.5 font-medium text-foreground hover:bg-accent"
          >
            Retry
          </button>
        </div>
      </div>
    );
  }

  return (
    <Routes>
      <Route path="/auth/callback" element={<AuthCallback />} />
      <Route path="/login" element={<Login phoneFirst={phoneFirst} />} />
      {/* Dari Link's sign-out works whether or not anyone is signed in. */}
      <Route path="/link/sign-out" element={<LinkSignOut />} />
      {auth.status === "signed_out" ? (
        <Route path="*" element={<RedirectToLogin />} />
      ) : (
        children(auth.session)
      )}
    </Routes>
  );
}

function RedirectToLogin() {
  const location = useLocation();
  return <Navigate to={loginPath(`${location.pathname}${location.search}${location.hash}`)} replace />;
}
