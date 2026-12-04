import { expect, mock, test } from "bun:test";
import React, {
  type ButtonHTMLAttributes,
  type InputHTMLAttributes,
} from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";

import type { OrganizationCredential } from "../src/lib/auth";

mock.module("@/components/ui/button", () => ({
  Button: (props: ButtonHTMLAttributes<HTMLButtonElement>) => (
    <button {...props} />
  ),
}));
mock.module("@/components/EvalFormSections", () => ({
  HelpTooltip: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));
mock.module("@/components/ui/input", () => ({
  Input: (props: InputHTMLAttributes<HTMLInputElement>) => <input {...props} />,
}));
mock.module("@/components/ui/dialog-classes", () => ({
  DIALOG_CONTENT_CLASS: "",
  DIALOG_OVERLAY_CLASS: "",
}));
// Render menu items inline so the static markup shows each row's actions.
mock.module("@/components/ui/dropdown-menu", () => ({
  DropdownMenu: ({ children }: { children: React.ReactNode }) => (
    <>{children}</>
  ),
  DropdownMenuTrigger: ({ children }: { children: React.ReactNode }) => (
    <>{children}</>
  ),
  DropdownMenuContent: ({ children }: { children: React.ReactNode }) => (
    <menu>{children}</menu>
  ),
  DropdownMenuItem: ({ children }: { children: React.ReactNode }) => (
    <li>{children}</li>
  ),
  DropdownMenuCheckboxItem: ({
    children,
    checked,
  }: {
    children: React.ReactNode;
    checked?: boolean;
  }) => (
    <li role="menuitemcheckbox" aria-checked={checked}>
      {children}
    </li>
  ),
  DropdownMenuSeparator: () => null,
}));
mock.module("@/lib/auth", () => ({
  createProviderCredential: () => undefined,
  deleteProviderCredential: () => undefined,
  listCredentials: () => undefined,
  updateProviderCredential: () => undefined,
}));
const utils = await import("../src/lib/utils");
mock.module("@/lib/utils", () => utils);
const logo = await import("../src/components/SubscriptionLogo");
mock.module("@/components/SubscriptionLogo", () => logo);
const connectDialog =
  await import("../src/components/SubscriptionConnectDialog");
mock.module("@/components/SubscriptionConnectDialog", () => connectDialog);

const CREDENTIAL: OrganizationCredential = {
  id: "cred_1",
  name: "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN",
  label: null,
  provider: "anthropic",
  auth_scheme: "oauth",
  safe_metadata: { account_email: "first@example.test" },
  payload_version: 1,
  credential_kind: "oauth",
  credential_scope: "user",
  owner_user_id: "usr_1",
  oauth_provider: "anthropic_claude_code",
  created_by_user_id: "usr_1",
  updated_by_user_id: "usr_1",
  created_at: "2026-09-19T10:00:00Z",
  updated_at: "2026-09-19T10:00:00Z",
  last_used_at: null,
  unavailable_until: null,
  unavailable_reason: null,
  model_holds: [],
  subscription_active: true,
  deleted_at: null,
  usage: null,
};

const { SubscriptionCredentials, subscriptionTitle } =
  await import("../src/components/SubscriptionCredentials");

function render(credentials: OrganizationCredential[]) {
  return renderToStaticMarkup(
    <MemoryRouter>
      <SubscriptionCredentials
        credentials={credentials}
        onRequestRemove={() => undefined}
      />
    </MemoryRouter>,
  );
}

const shown = (markup: string) => markup.replaceAll("&#x27;", "'");

test("offers one Add button per plan", () => {
  const markup = render([]);

  expect(markup).toContain("Personal Subscriptions");
  const plans = [
    "Codex",
    "Claude Code",
    "Grok",
    "Muse Code",
    "OpenCode Go",
    "Vercel Token Pass",
  ];
  const added = plans.map((plan) =>
    markup.indexOf(`aria-label="Add ${plan} Subscription"`),
  );
  expect(added).not.toContain(-1);
  expect(added).toEqual([...added].sort((left, right) => left - right));
  expect(markup).toContain('aria-label="Buy Codex Subscription"');
  expect(markup).toContain('aria-label="Buy Vercel Token Pass Subscription"');
  expect(markup).not.toContain("<table");
});

test("names a subscription by its label, then account email, then numbered plan", () => {
  expect(subscriptionTitle({ ...CREDENTIAL, label: "Work Max" })).toBe(
    "Work Max",
  );
  expect(subscriptionTitle(CREDENTIAL)).toBe("first@example.test");
  expect(subscriptionTitle({ ...CREDENTIAL, safe_metadata: {} })).toBe(
    "Claude Code",
  );
  expect(subscriptionTitle({ ...CREDENTIAL, safe_metadata: {} }, 1)).toBe(
    "Claude Code 2",
  );

  const markup = render([{ ...CREDENTIAL, label: "Work Max" }]);
  expect(markup).toContain("Work Max");
  // The account email moves to the details line under a custom name.
  expect(markup).toContain("first@example.test · Never Used");
  expect(markup).toContain('aria-label="Manage Work Max"');
  expect(markup).toContain("Disconnect");
  for (const action of ["Rename", "Reconnect", "Mark Available"]) {
    expect(markup).not.toContain(action);
  }
});

// Dari holds no subscription plans: one it stored before serves nothing, is
// deleted soon, and says how to connect it on the user's computer instead.
for (const [provider, cliName, vendor] of [
  ["anthropic_claude_code", "claude-code", "Anthropic"],
  ["opencode_go", "opencode-go", "OpenCode"],
  ["vercel_token_pass", "vercel-token-pass", "Vercel"],
] as const) {
  test(`a stored ${provider} plan is marked Removed, with how to connect it locally`, () => {
    const markup = render([{ ...CREDENTIAL, oauth_provider: provider, cloud_removed: true }]);
    expect(markup).toContain("Removed");
    expect(shown(markup)).toContain(`${vendor}'s terms don't allow Dari to store your sign-in`);
    expect(markup).toContain(`dari accounts subscription connect ${cliName} --on local`);
    expect(markup).not.toContain('role="meter"');
  });
}

test("lists a plan's stored rows in connection order", () => {
  const markup = render([
    // Listed out of connection order; rows follow connection order.
    {
      ...CREDENTIAL,
      id: "cred_3",
      name: "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN_3",
      safe_metadata: { account_email: "third@example.test" },
      created_at: "2026-09-21T10:00:00Z",
    },
    CREDENTIAL,
    {
      ...CREDENTIAL,
      id: "cred_2",
      name: "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN_2",
      safe_metadata: { account_email: "second@example.test" },
      created_at: "2026-09-20T10:00:00Z",
    },
  ]);

  const first = markup.indexOf("first@example.test");
  const second = markup.indexOf("second@example.test");
  const third = markup.indexOf("third@example.test");
  expect(first).toBeGreaterThan(-1);
  expect(first).toBeLessThan(second);
  expect(second).toBeLessThan(third);
});
