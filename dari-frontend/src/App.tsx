import { useEffect } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";

import { useAuthState } from "@/lib/auth";
import { capturePostHogPageView, resetPostHog } from "@/lib/posthog";
import AcceptInvitation from "@/routes/AcceptInvitation";
import Admin from "@/routes/Admin";
import ApiKeys from "@/routes/ApiKeys";
import AppLayout from "@/routes/AppLayout";
import AuthCallback from "@/routes/AuthCallback";
import ConnectedApps from "@/routes/ConnectedApps";
import Credentials from "@/routes/Credentials";
import ModelNew, { ModelEdit, ModelView } from "@/routes/ModelNew";
import Models from "@/routes/Models";
import { ActivityAccessBoundary } from "@/routes/observability/ActivityAccessBoundary";
import { ActivityLayout } from "@/routes/observability/ActivityLayout";
import ActivityOverviewPage from "@/routes/observability/ActivityOverviewPage";
import ActivitySectionPage from "@/routes/observability/ActivitySectionPage";
import ConversationDetailPage from "@/routes/observability/ConversationDetailPage";
import EvalDetail from "@/routes/EvalDetail";
import EvalNew from "@/routes/EvalNew";
import Evals from "@/routes/Evals";
import LinkAuthorize from "@/routes/LinkAuthorize";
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
        Loading…
      </div>
    );
  }

  if (auth.status === "error") {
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
      <Route path="/login" element={<Login />} />
      {auth.status === "signed_out" ? (
        <Route path="*" element={<RedirectToLogin />} />
      ) : (
        <>
        {/* An app's "Connect with Dari" popup: the consent page, without the app shell. */}
        <Route path="/link/authorize" element={<LinkAuthorize />} />
        <Route element={<AppLayout session={auth.session} />}>
          <Route index element={<Navigate to="/routers" replace />} />
          <Route path="/router" element={<Navigate to="/routers" replace />} />
          <Route path="/router/new" element={<Navigate to="/routers/new" replace />} />
          <Route path="/router/:routerId" element={<RouterDetail />} />
          <Route path="/routers" element={<Router />} />
          <Route path="/routers/new" element={<RouterNew />} />
          <Route path="/routers/:routerId" element={<RouterDetail />} />
          <Route path="/models" element={<Models />} />
          <Route path="/models/new" element={<ModelNew />} />
          <Route path="/models/edit" element={<ModelEdit />} />
          <Route path="/models/view" element={<ModelView />} />
          <Route path="/activity" element={<ActivityAccessBoundary />}>
            <Route element={<ActivityLayout />}>
              <Route index element={<ActivityOverviewPage />} />
              <Route
                path="people"
                element={<ActivitySectionPage section="people" />}
              />
              <Route
                path="conversations"
                element={<ActivitySectionPage section="conversations" />}
              />
              <Route
                path="routing"
                element={<ActivitySectionPage section="routing" />}
              />
              <Route
                path="tools"
                element={<ActivitySectionPage section="tools" />}
              />
              <Route
                path="skills"
                element={<ActivitySectionPage section="skills" />}
              />
            </Route>
            <Route
              path="conversations/:conversationRef"
              element={<ConversationDetailPage />}
            />
          </Route>
          <Route path="/evals" element={<Evals />} />
          <Route path="/evals/new" element={<EvalNew />} />
          <Route path="/evals/:evalId" element={<EvalDetail />} />
          <Route path="/admin" element={<Navigate to="/admin/organizations" replace />} />
          <Route path="/admin/:section" element={<Admin />} />
          <Route path="/api-keys" element={<ApiKeys />} />
          <Route path="/credentials" element={<CredentialsRoute />} />
          <Route path="/connected-apps" element={<ConnectedApps />} />
          <Route path="/invitations/:invitationId/accept" element={<AcceptInvitation />} />
          <Route path="/usage" element={<Usage />} />
          <Route path="/settings" element={<Settings />} />
          <Route path="*" element={<Navigate to="/routers" replace />} />
        </Route>
        </>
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

// Dari Link's "Manage On Dari" links once pointed at
// `/credentials?section=connected-apps&grant=<id>`.
function CredentialsRoute() {
  const location = useLocation();
  const params = new URLSearchParams(location.search);
  if (params.get("section") === "connected-apps") {
    const grant = params.get("grant");
    return (
      <Navigate
        to={grant ? `/connected-apps?grant=${encodeURIComponent(grant)}` : "/connected-apps"}
        replace
      />
    );
  }
  return <Credentials />;
}
