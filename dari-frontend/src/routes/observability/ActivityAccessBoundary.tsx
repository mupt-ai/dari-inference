import { useEffect } from "react";
import { Outlet, useNavigate, useOutletContext } from "react-router-dom";

import { canViewOrganizationActivity } from "@/lib/organizationRoles";
import type { AppContext } from "@/routes/AppLayout";

export function ActivityAccessBoundary() {
  const ctx = useOutletContext<AppContext>();
  const navigate = useNavigate();
  const canView = canViewOrganizationActivity(ctx.currentOrg.role);

  useEffect(() => {
    if (!canView) navigate("/routers", { replace: true });
  }, [canView, navigate]);

  if (!canView) return null;
  return <Outlet context={ctx} />;
}
