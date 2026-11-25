import { expect, mock, test } from "bun:test";
import React, {
  type ButtonHTMLAttributes,
  type InputHTMLAttributes,
} from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";

import type { LocalSubscription, OrganizationCredential } from "../src/lib/auth";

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
  completeSubscriptionOAuth: () => undefined,
  createProviderCredential: () => undefined,
  deleteProviderCredential: () => undefined,
  listCredentials: () => undefined,
  markCredentialAvailable: () => undefined,
  renameSubscription: () => undefined,
  setSubscriptionAutoReset: () => undefined,
  startSubscriptionOAuth: () => undefined,
  updateProviderCredential: () => undefined,
}));
const utils = await import("../src/lib/utils");
mock.module("@/lib/utils", () => utils);
const logo = await import("../src/components/SubscriptionLogo");
mock.module("@/components/SubscriptionLogo", () => logo);
const picker = await import("../src/components/onboarding/OnboardingPicker");
mock.module("@/components/onboarding/OnboardingPicker", () => picker);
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
  auto_redeem_resets: false,
  deleted_at: null,
  usage: null,
};

const { SubscriptionCredentials, subscriptionTitle } =
  await import("../src/components/SubscriptionCredentials");

function render(
  credentials: OrganizationCredential[],
  localSubscriptions: LocalSubscription[] = [],
) {
  return renderToStaticMarkup(
    <MemoryRouter>
      <SubscriptionCredentials
        organizationId="org_123"
        credentials={credentials}
        localSubscriptions={localSubscriptions}
        onSaved={() => undefined}
        onRequestRemove={() => undefined}
        onInfo={() => undefined}
      />
    </MemoryRouter>,
  );
}

test("offers one Add button per plan and an empty state", () => {
  const markup = render([]);

  expect(markup).toContain("Personal Subscriptions");
  const plans = [
    "Codex",
    "Claude Code",
    "GitHub Copilot",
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
  expect(markup.split("Not Connected")).toHaveLength(plans.length + 1);
  expect(markup).toContain('aria-label="Buy Codex Subscription"');
  expect(markup).toContain('aria-label="Buy Claude Code Subscription"');
  expect(markup).toContain('aria-label="Buy Muse Code Subscription"');
  expect(markup).toContain('aria-label="Buy OpenCode Go Subscription"');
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
  for (const action of ["Rename", "Reconnect", "Disconnect"]) {
    expect(markup).toContain(action);
  }
});

test("shows an exhausted subscription with its reset time and a Mark Available action", () => {
  const heldUntil = new Date(Date.now() + 3 * 3600_000).toISOString();
  const held = render([
    {
      ...CREDENTIAL,
      unavailable_until: heldUntil,
      unavailable_reason: "Claude Code five hour usage limit reached.",
      usage: {
        utilization: 1,
        resets_at: heldUntil,
        windows: [{ label: "5 Hour", minutes: 300, utilization: 1, resets_at: heldUntil }],
      },
    },
  ]);
  // The bar alone says which limit is reached: full and red.
  expect(held).toContain('aria-label="5 Hour Usage" aria-valuenow="100"');
  expect(held).toContain("bg-destructive");
  expect(held).toContain("Resets ");
  expect(held).toContain("Mark Available");
  expect(held).toContain('title="Claude Code five hour usage limit reached."');

  // A hold that already passed shows no limit.
  const expired = render([
    {
      ...CREDENTIAL,
      unavailable_until: new Date(Date.now() - 60_000).toISOString(),
    },
  ]);
  expect(expired).not.toContain("bg-destructive");
  expect(expired).not.toContain("Mark Available");
});

test("shows a model at its own limit while the plan serves the rest", () => {
  const held = render([
    {
      ...CREDENTIAL,
      model_holds: [
        {
          model: "anthropic/claude-fable-5",
          display_name: "Claude Fable 5",
          unavailable_until: new Date(Date.now() + 3 * 86400_000).toISOString(),
          reason: "Claude Code seven day opus usage limit reached.",
        },
      ],
    },
  ]);
  expect(held).toContain("Claude Fable 5");
  expect(held).toContain("Limit Reached");
  expect(held).toContain('title="Claude Code seven day opus usage limit reached."');
  // The plan's own windows keep their headroom; only the model is full.
  expect(held).toContain('aria-label="Claude Fable 5 Usage" aria-valuenow="100"');
  expect(held).not.toContain('aria-label="5 Hour Usage" aria-valuenow="100"');
  expect(held).toContain("Mark Available");

  const expired = render([
    {
      ...CREDENTIAL,
      model_holds: [
        {
          model: "anthropic/claude-fable-5",
          display_name: "Claude Fable 5",
          unavailable_until: new Date(Date.now() - 60_000).toISOString(),
          reason: "Claude Code seven day opus usage limit reached.",
        },
      ],
    },
  ]);
  expect(expired).not.toContain("Limit Reached");
  expect(expired).not.toContain("Mark Available");
});

test("a Muse Code plan shows its five hour and weekly windows", () => {
  const markup = render([
    {
      ...CREDENTIAL,
      oauth_provider: "meta_muse",
      usage: {
        utilization: 0.61,
        resets_at: new Date(Date.now() + 80 * 3600_000).toISOString(),
        windows: [
          { label: "5 Hour", minutes: 300, utilization: 0.12, resets_at: new Date(Date.now() + 3600_000).toISOString() },
          { label: "Weekly", minutes: 10080, utilization: 0.61, resets_at: new Date(Date.now() + 80 * 3600_000).toISOString() },
        ],
      },
    },
  ]);
  expect(markup).toContain('aria-label="5 Hour Usage" aria-valuenow="12"');
  expect(markup).toContain('aria-label="Weekly Usage" aria-valuenow="61"');
});

test("an OpenCode Go plan shows its monthly window", () => {
  const month = new Date(Date.now() + 20 * 86400_000).toISOString();
  const markup = render([
    {
      ...CREDENTIAL,
      oauth_provider: "opencode_go",
      usage: {
        utilization: 0.75,
        resets_at: month,
        windows: [
          { label: "5 Hour", minutes: 300, utilization: 0.3, resets_at: new Date(Date.now() + 3600_000).toISOString() },
          { label: "Weekly", minutes: 10080, utilization: 0.5, resets_at: new Date(Date.now() + 2 * 86400_000).toISOString() },
          { label: "Monthly", minutes: 43200, utilization: 0.75, resets_at: month },
        ],
      },
    },
  ]);
  expect(markup).toContain('aria-label="Weekly Usage" aria-valuenow="50"');
  expect(markup).toContain('aria-label="Monthly Usage" aria-valuenow="75"');
});

test("the weekly window outlives a five hour window that has reset", () => {
  const markup = render([
    {
      ...CREDENTIAL,
      usage: {
        utilization: 0.9,
        resets_at: new Date(Date.now() - 60_000).toISOString(),
        windows: [
          {
            label: "5 Hour",
            minutes: 300,
            utilization: 0.9,
            resets_at: new Date(Date.now() - 60_000).toISOString(),
          },
          {
            label: "Weekly",
            minutes: 10080,
            utilization: 0.3,
            resets_at: new Date(Date.now() + 50 * 3600_000).toISOString(),
          },
        ],
      },
    },
  ]);
  expect(markup).not.toContain("5 Hour Usage");
  expect(markup).toContain('aria-label="Weekly Usage" aria-valuenow="30"');
});

test("groups subscriptions by plan in switching order with held ones at their limit", () => {
  const markup = render([
    // Listed out of connection order; rows follow connection order.
    {
      ...CREDENTIAL,
      id: "cred_3",
      name: "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN_3",
      safe_metadata: { account_email: "third@example.test" },
      created_at: "2026-09-21T10:00:00Z",
      subscription_active: false,
    },
    {
      ...CREDENTIAL,
      subscription_active: false,
      unavailable_until: new Date(Date.now() + 3 * 3600_000).toISOString(),
      usage: {
        utilization: 1,
        resets_at: new Date(Date.now() + 3 * 3600_000).toISOString(),
        windows: [
          {
            label: "5 Hour",
            minutes: 300,
            utilization: 1,
            resets_at: new Date(Date.now() + 3 * 3600_000).toISOString(),
          },
        ],
      },
    },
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
  expect(markup).toContain('aria-label="Add Claude Code Subscription"');
  expect(first).toBeGreaterThan(-1);
  expect(first).toBeLessThan(second);
  expect(second).toBeLessThan(third);
  expect(markup.slice(first, second)).toContain("bg-destructive");
  expect(markup.slice(second)).not.toContain("bg-destructive");
});

test("shows plan badges beside the account name, after banked resets", () => {
  const markup = render([
    {
      ...CREDENTIAL,
      safe_metadata: { account_email: "first@example.test", plan: "Max" },
    },
    {
      ...CREDENTIAL,
      id: "cred_codex",
      name: "OPENAI_CODEX_OAUTH_TOKEN",
      safe_metadata: { account_email: "plus@example.test", plan: "Plus" },
      provider: "openai",
      oauth_provider: "openai_codex",
      auto_redeem_resets: true,
    },
  ]);

  // Claude Code and Codex subscriptions can both spend banked resets.
  expect(markup.split("Use Banked Resets")).toHaveLength(3);
  expect(markup.split('aria-checked="true">Use Banked Resets')).toHaveLength(2);
  // The row shows the setting without opening the menu.
  expect(markup.split(">Banked Resets</span>")).toHaveLength(2);
  expect(markup).toMatch(/Banked Resets<\/span><span[^>]*>Plus Plan<\/span>/);
  expect(markup).toMatch(/first@example.test<\/span><span[^>]*>Max Plan<\/span>/);
  expect(markup).not.toMatch(/<p[^>]*>[^<]*(?:Plus|Max) Plan/);
});

test("shows each usage window until it resets", () => {
  const resetsAt = new Date(Date.now() + 2 * 60 * 60 * 1000).toISOString();
  const weekResetsAt = new Date(Date.now() + 96 * 60 * 60 * 1000).toISOString();
  const markup = render([
    {
      ...CREDENTIAL,
      subscription_active: true,
      usage: {
        utilization: 0.62,
        resets_at: resetsAt,
        windows: [
          { label: "5 Hour", minutes: 300, utilization: 0.62, resets_at: resetsAt },
          { label: "Weekly", minutes: 10080, utilization: 0.2, resets_at: weekResetsAt },
          { label: "Claude Fable Weekly", model_family: "fable", minutes: 10080, utilization: 0.73, resets_at: weekResetsAt },
        ],
      },
    },
  ]);
  expect(markup).toContain('aria-label="5 Hour Usage" aria-valuenow="62"');
  expect(markup).toContain('aria-label="Weekly Usage" aria-valuenow="20"');

  expect(markup).toContain('aria-label="Claude Fable Weekly Usage" aria-valuenow="73"');

  const expired = render([
    {
      ...CREDENTIAL,
      usage: {
        utilization: 0.62,
        resets_at: "2026-01-01T00:00:00Z",
        windows: [],
      },
    },
  ]);
  expect(expired).not.toContain('role="meter"');
});

test("shows a plan on the user's own gateway read-only, with its usage", () => {
  const resetsAt = new Date(Date.now() + 2 * 3600_000).toISOString();
  const markup = render([], [
    {
      id: "lsub_1",
      gateway_id: "gw_1",
      gateway_name: "Laptop",
      local_id: "claude-1",
      provider: "anthropic_claude_code",
      label: null,
      account_email: "me@example.test",
      plan: "Max",
      connected_at: "2026-11-20T10:00:00Z",
      updated_at: "2026-11-24T10:00:00Z",
      last_used_at: null,
      unavailable_until: null,
      unavailable_reason: null,
      model_holds: [],
      usage: {
        utilization: 0.42,
        resets_at: resetsAt,
        windows: [{ label: "5 Hour", minutes: 300, utilization: 0.42, resets_at: resetsAt }],
      },
    },
  ]);

  expect(markup).toContain("me@example.test");
  expect(markup).toContain("On Laptop");
  expect(markup).toContain("Max Plan");
  expect(markup).toContain("42%");
  expect(markup).toContain("dari accounts subscription connect claude-code");
  // Hosted actions are not offered for it.
  expect(markup).not.toContain('aria-label="Manage me@example.test"');
  expect(markup.split("Not Connected")).toHaveLength(7);
});
