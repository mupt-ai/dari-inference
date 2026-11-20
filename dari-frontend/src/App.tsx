import { Navigate, Route } from "react-router-dom";

import AcceptInvitation from "@/routes/AcceptInvitation";
import Admin from "@/routes/Admin";
import ApiKeys from "@/routes/ApiKeys";
import AppLayout from "@/routes/AppLayout";
import { AuthRoutes } from "@/routes/AuthRoutes";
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
import LinkSignIn from "@/routes/LinkSignIn";
import Evals from "@/routes/Evals";
import Router from "@/routes/Router";
import RouterDetail from "@/routes/RouterDetail";
import RouterNew from "@/routes/RouterNew";
import Settings from "@/routes/Settings";
import PullRequestDetailPage from "@/routes/observability/PullRequestDetailPage";
import Usage from "@/routes/Usage";

export default function App() {
  return (
    <AuthRoutes>
      {(session) => (
        <>
          <Route path="/link/sign-in" element={<LinkSignIn />} />
          <Route element={<AppLayout session={session} />}>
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
                <Route
                  path="pull-requests"
                  element={<ActivitySectionPage section="pull-requests" />}
                />
              </Route>
              <Route
                path="conversations/:conversationRef"
                element={<ConversationDetailPage />}
              />
              <Route
                path="pull-requests/:owner/:repo/:number"
                element={<PullRequestDetailPage />}
              />
            </Route>
            <Route path="/evals" element={<Evals />} />
            <Route path="/evals/new" element={<EvalNew />} />
            <Route path="/evals/:evalId" element={<EvalDetail />} />
            <Route path="/admin" element={<Navigate to="/admin/organizations" replace />} />
            <Route path="/admin/:section" element={<Admin />} />
            <Route path="/api-keys" element={<ApiKeys />} />
            <Route path="/credentials" element={<Credentials />} />
            <Route path="/invitations/:invitationId/accept" element={<AcceptInvitation />} />
            <Route path="/usage" element={<Usage />} />
            <Route path="/settings" element={<Settings />} />
            <Route path="*" element={<Navigate to="/routers" replace />} />
          </Route>
        </>
      )}
    </AuthRoutes>
  );
}
