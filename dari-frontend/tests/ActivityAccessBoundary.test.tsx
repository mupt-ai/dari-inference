import { expect, mock, test } from "bun:test";
import { renderToStaticMarkup } from "react-dom/server";
import {
  Outlet,
  Route,
  Routes,
} from "react-router-dom";
import { StaticRouter } from "react-router-dom/server";

import type { AppContext } from "../src/routes/AppLayout";

const organizationRoles = await import("../src/lib/organizationRoles");
mock.module("@/lib/organizationRoles", () => organizationRoles);
const activityViews = await import("../src/routes/observability/activityViews");
mock.module("@/routes/observability/activityViews", () => activityViews);

const { ActivityAccessBoundary } = await import(
  "../src/routes/observability/ActivityAccessBoundary"
);

test("renders all of Activity only for owners and admins", () => {
  expect(renderBoundary("owner")).toContain("Activity Child");
  expect(renderBoundary("admin")).toContain("Activity Child");
  expect(renderBoundary("member")).not.toContain("Activity Child");
});

test("renders a member's own agent sessions", () => {
  expect(renderBoundary("member", "/activity/conversations")).toContain("Sessions Child");
  expect(renderBoundary("member", "/activity/conversations/rreq_1")).toContain("Session Child");
});

function renderBoundary(role: "owner" | "admin" | "member", location = "/activity"): string {
  const context = {
    currentOrg: { id: "org_123", name: "Example", role },
  } as AppContext;
  return renderToStaticMarkup(
    <StaticRouter location={location}>
      <Routes>
        <Route element={<Outlet context={context} />}>
          <Route path="/activity" element={<ActivityAccessBoundary />}>
            <Route index element={<span>Activity Child</span>} />
            <Route path="conversations" element={<span>Sessions Child</span>} />
            <Route path="conversations/:ref" element={<span>Session Child</span>} />
          </Route>
        </Route>
      </Routes>
    </StaticRouter>,
  );
}
