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
import Login from "@/routes/Login";
import Router from "@/routes/Router";
import RouterDetail from "@/routes/RouterDetail";
import RouterNew from "@/routes/RouterNew";
import Settings from "@/routes/Settings";
import Usage from "@/routes/Usage";

export default function App() {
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

  return (
    <Routes>
      <Route path="/auth/callback" element={<AuthCallback />} />
      <Route path="/login" element={<Login />} />
      {auth.status === "signed_out" ? (
        <Route path="*" element={<RedirectToLogin />} />
      ) : (
        <Route element={<AppLayout session={auth.session} />}>
          <Route index element={<Navigate to="/agents" replace />} />
          <Route path="/agents" element={<AgentsIndex />} />
          <Route path="/router" element={<Navigate to="/routers" replace />} />
          <Route path="/router/new" element={<Navigate to="/routers/new" replace />} />
          <Route path="/router/:routerId" element={<RouterDetail />} />
          <Route path="/routers" element={<Router />} />
          <Route path="/routers/new" element={<RouterNew />} />
          <Route path="/routers/:routerId" element={<RouterDetail />} />
          <Route path="/agents/:agentId" element={<AgentSessions />} />
          <Route path="/agents/:agentId/versions" element={<AgentVersions />} />
          <Route path="/agents/:agentId/versions/:versionId" element={<AgentVersionDetail />} />
          <Route path="/agents/:agentId/settings" element={<AgentSettings />} />
          <Route path="/agents/:agentId/sessions/:sessionId" element={<AgentSessionDetail />} />
          <Route path="/admin" element={<Admin />} />
          <Route path="/api-keys" element={<ApiKeys />} />
          <Route path="/invitations/:invitationId/accept" element={<AcceptInvitation />} />
          <Route path="/usage" element={<Usage />} />
          <Route path="/settings" element={<Settings />} />
          <Route path="*" element={<Navigate to="/agents" replace />} />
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
