import { useEffect } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";

import { useAuthState } from "@/lib/auth";
import { capturePostHogPageView, resetPostHog } from "@/lib/posthog";
import AcceptInvitation from "@/routes/AcceptInvitation";
import Admin from "@/routes/Admin";
import AgentSessionDetail from "@/routes/AgentSessionDetail";
import AgentSessions from "@/routes/AgentSessions";
import AgentSettings from "@/routes/AgentSettings";
import AgentVersionDetail from "@/routes/AgentVersionDetail";
import AgentVersions from "@/routes/AgentVersions";
import AgentsIndex from "@/routes/AgentsIndex";
import ApiKeys from "@/routes/ApiKeys";
import AppLayout from "@/routes/AppLayout";
import AuthCallback from "@/routes/AuthCallback";
import Credentials from "@/routes/Credentials";
import EvalDetail from "@/routes/EvalDetail";
import EvalNew from "@/routes/EvalNew";
import Evals from "@/routes/Evals";
import Landing from "@/routes/Landing";
import Login from "@/routes/Login";
import Router from "@/routes/Router";
import RouterDetail from "@/routes/RouterDetail";
import RouterNew from "@/routes/RouterNew";
import Settings from "@/routes/Settings";
import Usage from "@/routes/Usage";

export default function App() {
  const location = useLocation();
  const auth = useAuthState();

  useEffect(() => {
    if (auth.status === "signed_out") {
      resetPostHog();
    }
  }, [auth.status]);

  usePostHogPageViews();

  if (auth.status === "loading") {
    return (
      <div className="flex h-screen items-center justify-center text-muted-foreground">
        loading…
      </div>
    );
  }

  if (auth.status === "error") {
    if (location.pathname === "/") {
      return <Landing />;
    }
    if (location.pathname === "/login") {
      return <Login />;
    }
    if (location.pathname === "/auth/callback") {
      return <AuthCallback />;
    }

    return (
      <div className="flex h-screen items-center justify-center bg-background px-6">
        <div className="max-w-md border border-border bg-card p-6 text-sm">
          <h1 className="mb-2 text-base font-medium text-foreground">
            Could not load authentication
          </h1>
          <p className="mb-4 text-muted-foreground">{auth.message}</p>
          <button
            type="button"
            onClick={auth.retry}
            className="border border-border px-3 py-1.5 text-foreground hover:bg-muted"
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
      <Route path="/login" element={<Login />} />
      {auth.status === "signed_out" ? (
        <>
          <Route index element={<Landing />} />
          <Route path="*" element={<RedirectToLogin />} />
        </>
      ) : (
        <Route element={<AppLayout session={auth.session} />}>
          <Route index element={<Navigate to="/routers" replace />} />
          <Route path="/agents" element={<AgentsIndex />} />
          <Route path="/router" element={<Navigate to="/routers" replace />} />
          <Route path="/router/new" element={<Navigate to="/routers/new" replace />} />
          <Route path="/router/:routerId" element={<RouterDetail />} />
          <Route path="/routers" element={<Router />} />
          <Route path="/routers/new" element={<RouterNew />} />
          <Route path="/routers/:routerId" element={<RouterDetail />} />
          <Route path="/evals" element={<Evals />} />
          <Route path="/evals/new" element={<EvalNew />} />
          <Route path="/evals/:evalId" element={<EvalDetail />} />
          <Route path="/agents/:agentId" element={<AgentSessions />} />
          <Route path="/agents/:agentId/versions" element={<AgentVersions />} />
          <Route path="/agents/:agentId/versions/:versionId" element={<AgentVersionDetail />} />
          <Route path="/agents/:agentId/settings" element={<AgentSettings />} />
          <Route path="/agents/:agentId/sessions/:sessionId" element={<AgentSessionDetail />} />
          <Route path="/admin" element={<Navigate to="/admin/organizations" replace />} />
          <Route path="/admin/:section" element={<Admin />} />
          <Route path="/api-keys" element={<ApiKeys />} />
          <Route path="/credentials" element={<Credentials />} />
          <Route path="/invitations/:invitationId/accept" element={<AcceptInvitation />} />
          <Route path="/usage" element={<Usage />} />
          <Route path="/settings" element={<Settings />} />
          <Route path="*" element={<Navigate to="/routers" replace />} />
        </Route>
      )}
    </Routes>
  );
}

function RedirectToLogin() {
  const location = useLocation();

  useEffect(() => {
    const next = `${location.pathname}${location.search}${location.hash}`;
    if (next !== "/login") {
      window.sessionStorage.setItem("dari.loginNext", next);
    }
  }, [location.hash, location.pathname, location.search]);

  return <Navigate to="/login" replace />;
}

function usePostHogPageViews(): void {
  const location = useLocation();

  useEffect(() => {
    capturePostHogPageView();
  }, [location.pathname, location.search, location.hash]);
}
