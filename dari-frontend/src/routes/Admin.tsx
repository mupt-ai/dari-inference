import { Navigate, useOutletContext, useParams } from "react-router-dom";

import { OrganizationAdminPanel } from "@/components/admin/OrganizationAdminPanel";
import { RouterModelCatalogPanel } from "@/components/admin/RouterModelCatalogPanel";
import type { AppContext } from "@/routes/AppLayout";

type AdminSection = "organizations" | "router-models";

const SECTION_COPY: Record<AdminSection, string> = {
  organizations:
    "Search organizations, switch context, update limits, and grant credits.",
  "router-models": "Configure router setup catalog entries and price metadata.",
};

export default function Admin() {
  const ctx = useOutletContext<AppContext>();
  const section = useAdminSection();

  if (!section) return <Navigate to="/admin/organizations" replace />;

  return (
    <div className="px-6 py-6">
      <div className="mb-6">
        <h1 className="text-xl font-medium">Admin</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          {SECTION_COPY[section]}
        </p>
      </div>

      <OrganizationAdminPanel
        active={section === "organizations"}
        currentOrgId={ctx.currentOrg.id}
        onSwitchOrg={ctx.onSwitchOrg}
      />
      <RouterModelCatalogPanel active={section === "router-models"} />
    </div>
  );
}

function useAdminSection(): AdminSection | null {
  const { section } = useParams<{ section?: string }>();
  if (section === "organizations" || section === "router-models") {
    return section;
  }
  return null;
}
