import { Navigate, useOutletContext, useParams } from "react-router-dom";

import { OrganizationAdminPanel } from "@/components/admin/OrganizationAdminPanel";
import { RouterTemplatesPanel } from "@/components/admin/RouterTemplatesPanel";
import type { AppContext } from "@/routes/AppLayout";

type AdminSection = "organizations" | "router-templates";

const SECTION_COPY: Record<AdminSection, string> = {
  organizations:
    "Search organizations, switch context, update limits, and grant credits.",
  "router-templates":
    "Create and publish router configurations that organizations can copy into their workspace.",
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
      <RouterTemplatesPanel active={section === "router-templates"} />
    </div>
  );
}

function useAdminSection(): AdminSection | null {
  const { section } = useParams<{ section?: string }>();
  if (
    section === "organizations" ||
    section === "router-templates"
  ) {
    return section;
  }
  return null;
}
