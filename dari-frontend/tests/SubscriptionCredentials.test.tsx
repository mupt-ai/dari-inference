import { expect, mock, test } from "bun:test";
import React, {
  type ButtonHTMLAttributes,
  type InputHTMLAttributes,
} from "react";
import { renderToStaticMarkup } from "react-dom/server";

mock.module("@/components/ui/button", () => ({
  Button: (props: ButtonHTMLAttributes<HTMLButtonElement>) => <button {...props} />,
}));
mock.module("@/components/ui/input", () => ({
  Input: (props: InputHTMLAttributes<HTMLInputElement>) => <input {...props} />,
}));
mock.module("@/components/ui/dialog-classes", () => ({
  DIALOG_CONTENT_CLASS: "",
  DIALOG_OVERLAY_CLASS: "",
}));
mock.module("@/lib/auth", () => ({
  completeSubscriptionOAuth: () => undefined,
  createProviderCredential: () => undefined,
  deleteProviderCredential: () => undefined,
  markCredentialAvailable: () => undefined,
  startSubscriptionOAuth: () => undefined,
  updateProviderCredential: () => undefined,
}));
const utils = await import("../src/lib/utils");
mock.module("@/lib/utils", () => utils);
const subscriptionCredentialCard = await import(
  "../src/components/SubscriptionCredentialCard"
);
mock.module(
  "@/components/SubscriptionCredentialCard",
  () => subscriptionCredentialCard,
);

const { SubscriptionCredentials } = await import(
  "../src/components/SubscriptionCredentials"
);

test("renders personal subscriptions as a compact table", () => {
  const markup = renderToStaticMarkup(
    <SubscriptionCredentials
      organizationId="org_123"
      credentials={[]}
      onSaved={() => undefined}
      onRequestRemove={() => undefined}
      onInfo={() => undefined}
    />,
  );

  expect(markup).toContain("<table");
  expect(markup).toContain("Subscription");
  expect(markup).toContain("Status");
  expect(markup).toContain("Last Used");
  expect(markup).toContain("Updated");
  expect(markup).toContain("OpenAI Subscription");
  expect(markup).toContain("Claude Code Subscription");
  expect(markup).toContain('aria-label="Connect OpenAI Subscription"');
  expect(markup).toContain('aria-label="Connect Claude Code Subscription"');
});

test("explains the Pro plan requirement above the table when personal subscriptions are gated", async () => {
  const { MemoryRouter } = await import("react-router-dom");
  const gated = renderToStaticMarkup(
    <MemoryRouter>
      <SubscriptionCredentials
        organizationId="org_123"
        credentials={[]}
        planRequired
        onDismissPlanNotice={() => undefined}
        onSaved={() => undefined}
        onRequestRemove={() => undefined}
        onInfo={() => undefined}
      />
    </MemoryRouter>,
  );
  const allowed = renderToStaticMarkup(
    <SubscriptionCredentials
      organizationId="org_123"
      credentials={[]}
      onSaved={() => undefined}
      onRequestRemove={() => undefined}
      onInfo={() => undefined}
    />,
  );

  expect(gated).toContain('role="status"');
  expect(gated).toContain("Requires the Pro plan.");
  expect(gated).toContain('href="/usage"');
  expect(gated).toContain('aria-label="Dismiss Pro Plan Notice"');
  expect(gated.indexOf("Requires the Pro plan")).toBeLessThan(gated.indexOf("<table"));
  expect(allowed).not.toContain("Requires the Pro plan");
});

test("shows an exhausted subscription with its reset time and a Mark Available action", () => {
  const base = {
    id: "cred_1",
    name: "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN",
    label: null,
    provider: "anthropic",
    auth_scheme: "oauth" as const,
    safe_metadata: {},
    payload_version: 1,
    credential_kind: "oauth" as const,
    credential_scope: "user" as const,
    owner_user_id: "usr_1",
    oauth_provider: "anthropic_claude_code" as const,
    created_by_user_id: "usr_1",
    updated_by_user_id: "usr_1",
    created_at: "2026-09-19T10:00:00Z",
    updated_at: "2026-09-19T10:00:00Z",
    last_used_at: null,
    unavailable_reason: null,
    deleted_at: null,
  };
  const render = (unavailableUntil: string | null) =>
    renderToStaticMarkup(
      <SubscriptionCredentials
        organizationId="org_123"
        credentials={[
          {
            ...base,
            unavailable_until: unavailableUntil,
            unavailable_reason: unavailableUntil
              ? "Claude Code five hour usage limit reached."
              : null,
          },
        ]}
        onSaved={() => undefined}
        onRequestRemove={() => undefined}
        onInfo={() => undefined}
      />,
    );

  const exhausted = render(new Date(Date.now() + 3 * 3600_000).toISOString());
  expect(exhausted).toContain("Usage Limit Reached");
  expect(exhausted).toContain("Resets ");
  expect(exhausted).toContain('aria-label="Mark Claude Code Subscription Available"');
  expect(exhausted).toContain('title="Claude Code five hour usage limit reached."');

  // A hold that already passed reads as connected again.
  const expired = render(new Date(Date.now() - 60_000).toISOString());
  expect(expired).toContain("Connected");
  expect(expired).not.toContain("Usage Limit Reached");
  expect(expired).not.toContain("Mark Claude Code Subscription Available");
});
