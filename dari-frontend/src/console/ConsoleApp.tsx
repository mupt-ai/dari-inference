import { Navigate, Route } from "react-router-dom";

import Billing from "@/console/Billing";
import {
  ConsoleHome,
  ConsoleShell,
  ProjectLayout,
} from "@/console/ConsoleShell";
import NewProject from "@/console/NewProject";
import Overview from "@/console/Overview";
import ProjectSettings from "@/console/ProjectSettings";
import UserDetail from "@/console/UserDetail";
import Users from "@/console/Users";
import { AccountGate } from "@/routes/AppLayout";
import { AuthRoutes } from "@/routes/AuthRoutes";

/**
 * The developer console, for developers building on Dari Link. Each Dari Link
 * app is a project, picked beside the organization: how to connect it, the
 * users who connected, and its settings. Billing is the organization's, shown
 * in each project.
 */
export default function ConsoleApp() {
  return (
    <AuthRoutes>
      {(session) => (
        <Route
          element={
            <AccountGate>
              {(ctx) => <ConsoleShell session={session} ctx={ctx} />}
            </AccountGate>
          }
        >
          <Route index element={<ConsoleHome />} />
          <Route path="/new" element={<NewProject />} />
          <Route path="/projects/:clientId" element={<ProjectLayout />}>
            <Route index element={<Overview />} />
            <Route path="users" element={<Users />} />
            <Route path="users/:grantId" element={<UserDetail />} />
            <Route path="settings" element={<ProjectSettings />} />
            <Route path="billing" element={<Billing />} />
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      )}
    </AuthRoutes>
  );
}
