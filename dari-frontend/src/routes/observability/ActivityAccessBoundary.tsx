import { useEffect } from "react";
import { Outlet, useLocation, useNavigate, useOutletContext } from "react-router-dom";

import { canViewOrganizationActivity } from "@/lib/organizationRoles";
import type { AppContext } from "@/routes/AppLayout";
import { MEMBER_ACTIVITY_PATH } from "@/routes/observability/activityViews";

export function ActivityAccessBoundary() {
  const ctx = useOutletContext<AppContext>();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  // A member has their own agent sessions and nothing else of Activity.
  const canView =
    canViewOrganizationActivity(ctx.currentOrg.role) ||
    pathname === MEMBER_ACTIVITY_PATH ||
    pathname.startsWith(`${MEMBER_ACTIVITY_PATH}/`);

  useEffect(() => {
    if (!canView) navigate(MEMBER_ACTIVITY_PATH, { replace: true });
  }, [canView, navigate]);

  if (!canView) return null;
  return <Outlet context={ctx} />;
}
