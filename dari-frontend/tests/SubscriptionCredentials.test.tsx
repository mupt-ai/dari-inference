import { expect, mock, test } from "bun:test";
import React, {
  type ButtonHTMLAttributes,
  type InputHTMLAttributes,
} from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";

import type { LinkPlan } from "../src/lib/linkPlans";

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
const linkPlans = await import("../src/lib/linkPlans");
mock.module("@/lib/linkPlans", () => linkPlans);
const logo = await import("../src/components/SubscriptionLogo");
mock.module("@/components/SubscriptionLogo", () => logo);
const connectDialog =
  await import("../src/components/SubscriptionConnectDialog");
mock.module("@/components/SubscriptionConnectDialog", () => connectDialog);

const PLAN: LinkPlan = {
  id: "cred_1",
  kind: "anthropic_claude_code",
  title: "Claude",
  plan: "Claude Code",
  label: "first@example.test",
  account_email: "first@example.test",
  device: { id: "dev_1", name: "Work Mac", online: true },
  unavailable_until: null,
  usage: [],
};

const { SubscriptionCredentials } =
  await import("../src/components/SubscriptionCredentials");

function render(plans: LinkPlan[]) {
  return renderToStaticMarkup(
    <MemoryRouter>
      <SubscriptionCredentials plans={plans} />
    </MemoryRouter>,
  );
}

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

test("lists each plan under its kind with its computer and quota windows", () => {
  const resets = new Date(Date.now() + 3_600_000).toISOString();
  const markup = render([
    {
      ...PLAN,
      usage: [
        { window_minutes: 300, utilization: 0.58, resets_at: resets },
        // A window that has reset says nothing about the plan now.
        { window_minutes: 10080, utilization: 0.9, resets_at: "2026-01-01T00:00:00Z" },
      ],
    },
    {
      ...PLAN,
      id: "cred_2",
      kind: "openai_codex",
      label: "second@example.test",
      account_email: "second@example.test",
      device: { id: "dev_2", name: "Home Mac", online: false },
    },
  ]);

  // Codex is listed before Claude Code.
  expect(markup.indexOf("second@example.test")).toBeLessThan(
    markup.indexOf("first@example.test"),
  );
  expect(markup).toContain("Work Mac");
  expect(markup).toContain("Home Mac");
  expect(markup).toContain("5 Hour · 58% Used");
  expect(markup).toContain('aria-valuenow="58"');
  expect(markup).not.toContain("Weekly");
  expect(markup).toContain("Usage Not Reported");
});

test("a plan held at its limit says so", () => {
  const markup = render([
    { ...PLAN, unavailable_until: new Date(Date.now() + 3_600_000).toISOString() },
  ]);
  expect(markup).toContain("Limit Reached");
  expect(markup).not.toContain("Usage Not Reported");
});

test("one account on two computers is one row naming both", () => {
  const resets = new Date(Date.now() + 3_600_000).toISOString();
  const markup = render([
    { ...PLAN, usage: [{ window_minutes: 300, utilization: 0.4, resets_at: resets }] },
    {
      ...PLAN,
      id: "cred_2",
      device: { id: "dev_2", name: "Home Mac", online: false },
      usage: [{ window_minutes: 300, utilization: 0.58, resets_at: resets }],
    },
  ]);
  expect(markup.split("first@example.test").length - 1).toBe(2); // name and meter label
  expect(markup).toContain("Work Mac");
  expect(markup).toContain("Home Mac");
  // The account has one quota: its highest reading.
  expect(markup).toContain("5 Hour · 58% Used");
  expect(markup).not.toContain("40% Used");
});
