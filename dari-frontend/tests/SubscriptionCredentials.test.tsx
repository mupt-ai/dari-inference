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
