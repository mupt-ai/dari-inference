import { Navigate, useOutletContext, useParams } from "react-router-dom";

import { OrganizationAdminPanel } from "@/components/admin/OrganizationAdminPanel";
import type { AppContext } from "@/routes/AppLayout";

export default function Admin() {
  const ctx = useOutletContext<AppContext>();
  const { section } = useParams<{ section?: string }>();

  if (section !== "organizations") return <Navigate to="/admin/organizations" replace />;

  return (
    <div className="px-6 py-6">
      <h1 className="mb-6 text-xl font-medium">Admin</h1>

      <OrganizationAdminPanel
        active={true}
        currentOrgId={ctx.currentOrg.id}
        onSwitchOrg={ctx.onSwitchOrg}
      />
    </div>
  );
}
