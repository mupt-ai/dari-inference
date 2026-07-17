import { Navigate, useOutletContext, useParams } from "react-router-dom";

import { OrganizationAdminPanel } from "@/components/admin/OrganizationAdminPanel";
import type { AppContext } from "@/routes/AppLayout";

export default function Admin() {
  const ctx = useOutletContext<AppContext>();
  const { section } = useParams<{ section?: string }>();

  if (section !== "organizations") {
    return <Navigate to="/admin/organizations" replace />;
  }

  return (
    <div className="px-6 py-6">
      <div className="mb-6">
        <h1 className="text-xl font-medium">Admin</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Search organizations, switch context, update limits, and grant credits.
        </p>
      </div>

      <OrganizationAdminPanel
        active
        currentOrgId={ctx.currentOrg.id}
        onSwitchOrg={ctx.onSwitchOrg}
      />
    </div>
  );
}
