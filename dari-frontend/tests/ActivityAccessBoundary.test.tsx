import { expect, mock, test } from "bun:test";
import { renderToStaticMarkup } from "react-dom/server";
import {
  Outlet,
  Route,
  Routes,
} from "react-router-dom";
import { StaticRouter } from "react-router-dom/server";

import type { AppContext } from "../src/routes/AppLayout";

mock.module("@/lib/organizationRoles", () => ({
  canViewOrganizationActivity: (role: string) =>
    role === "owner" || role === "admin",
}));

const { ActivityAccessBoundary } = await import(
  "../src/routes/observability/ActivityAccessBoundary"
);

test("renders Activity children only for owners and admins", () => {
  expect(renderBoundary("owner")).toContain("Activity Child");
  expect(renderBoundary("admin")).toContain("Activity Child");
  expect(renderBoundary("member")).not.toContain("Activity Child");
});

function renderBoundary(role: "owner" | "admin" | "member"): string {
  const context = {
    currentOrg: { id: "org_123", name: "Example", role },
  } as AppContext;
  return renderToStaticMarkup(
    <StaticRouter location="/activity">
      <Routes>
        <Route element={<Outlet context={context} />}>
          <Route path="/activity" element={<ActivityAccessBoundary />}>
            <Route index element={<span>Activity Child</span>} />
          </Route>
        </Route>
      </Routes>
    </StaticRouter>,
  );
}
