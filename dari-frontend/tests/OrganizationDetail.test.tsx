import { expect, mock, test } from "bun:test";
import type { ButtonHTMLAttributes } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import type { AdminOrganizationDetail } from "../src/lib/admin";

mock.module("@/components/ui/button", () => ({
  Button: (props: ButtonHTMLAttributes<HTMLButtonElement>) => (
    <button {...props} />
  ),
}));
mock.module("@/components/admin/LinkTermsSection", () => ({
  LinkTermsSection: () => null,
}));
mock.module("@/components/admin/OrganizationStatusBadges", () => ({
  ActiveBadge: () => null,
  DeletedBadge: () => null,
}));
const utils = await import("../src/lib/utils");
mock.module("@/lib/utils", () => utils);
const { OrganizationDetail } = await import(
  "../src/components/admin/OrganizationDetail"
);

const detail: AdminOrganizationDetail = {
  organization: {
    id: "org_personal",
    name: "Personal",
    slug: "personal",
    created_by_user_id: "usr_1",
    created_by_email: "user@example.test",
    created_at: "2026-10-01T00:00:00Z",
    deleted_at: null,
    credit_granted_usd: "0",
    credit_used_usd: "0",
    credit_remaining_usd: "0",
    billing_plan: "free",
    complimentary_pro: false,
  },
  users: [
    {
      user_id: "usr_1",
      email: "user@example.test",
      display_name: null,
      created_at: "2026-10-01T00:00:00Z",
      total_cost_usd: "0",
    },
  ],
  routers: [],
  link_terms: {
    free_users_per_month: null,
    price_per_user_usd: null,
    standard_free_users_per_month: 100,
    standard_price_per_user_usd: "0.25",
  },
};

test("each organization user row offers Erase User", () => {
  const markup = renderToStaticMarkup(
    <OrganizationDetail
      detail={detail}
      currentOrgId="org_other"
      switchingOrgId={null}
      onBack={() => undefined}
      onGrant={() => undefined}
      onSwitch={async () => undefined}
      updatingRouterId={null}
      onUpdateRouterRetention={async () => undefined}
      updatingComplimentaryPro={false}
      onUpdateComplimentaryPro={async () => undefined}
      onEraseUser={() => undefined}
      onLinkTermsSaved={() => undefined}
    />,
  );

  expect(markup).toContain("Actions");
  expect(markup).toContain("Erase User");
});
