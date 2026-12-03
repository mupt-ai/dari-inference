import { expect, mock, test } from "bun:test";
import React, { type ButtonHTMLAttributes, type InputHTMLAttributes } from "react";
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
// An open dialog's parts render in place, so the static markup shows its body.
// Root honors `open` because Bun shares module mocks across test files.
const passThrough = ({ children }: { children?: React.ReactNode }) => <>{children}</>;
mock.module("@radix-ui/react-dialog", () => ({
  Root: ({ open, children }: { open?: boolean; children?: React.ReactNode }) =>
    open ? <>{children}</> : null,
  Portal: passThrough,
  Overlay: () => null,
  Content: passThrough,
  Title: passThrough,
  Close: passThrough,
}));
// The same module mock as the other credentials tests, which share the process.
mock.module("@/lib/auth", () => ({
  completeSubscriptionOAuth: () => undefined,
  createProviderCredential: () => undefined,
  deleteProviderCredential: () => undefined,
  listCredentials: () => undefined,
  markCredentialAvailable: () => undefined,
  renameSubscription: () => undefined,
  startSubscriptionOAuth: () => undefined,
  updateProviderCredential: () => undefined,
}));
const utils = await import("../src/lib/utils");
mock.module("@/lib/utils", () => utils);
const logo = await import("../src/components/SubscriptionLogo");
mock.module("@/components/SubscriptionLogo", () => logo);
const picker = await import("../src/components/onboarding/OnboardingPicker");
mock.module("@/components/onboarding/OnboardingPicker", () => picker);

const { SubscriptionConnectDialog } = await import("../src/components/SubscriptionConnectDialog");

function render(
  provider: "anthropic_claude_code" | "openai_codex" | "xai_grok" | "meta_muse" | "opencode_go" | "vercel_token_pass",
) {
  return renderToStaticMarkup(
    <SubscriptionConnectDialog
      organizationId="org_1"
      target={{ mode: "add", provider }}
      onClose={() => {}}
      onSaved={() => {}}
      onInfo={() => {}}
    />,
  );
}

// What the dialog shows, without its markup.
const shown = (markup: string) => markup.replace(/<[^>]+>/g, "").replaceAll("&#x27;", "'");

const pressed = (markup: string) => markup.match(/aria-pressed="true"[^>]*>([^<]+)</)?.[1];

// Dari may not hold these plans: they connect only on the user's computer,
// with no Cloud choice and no sign-in here.
for (const [provider, cliName, vendor] of [
  ["anthropic_claude_code", "claude-code", "Anthropic"],
  ["openai_codex", "codex", "OpenAI"],
  ["xai_grok", "grok", "xAI"],
  ["meta_muse", "muse-code", "Meta"],
  ["opencode_go", "opencode-go", "OpenCode"],
] as const) {
  test(`a ${provider} plan connects only on the user's computer, with the CLI`, () => {
    const markup = render(provider);
    expect(pressed(markup)).toBeUndefined();
    expect(markup).not.toContain("Cloud");
    expect(shown(markup)).toContain("plans connect on your computer");
    expect(shown(markup)).toContain(`dari accounts subscription connect ${cliName} --on local`);
    expect(markup).not.toContain(`Continue To ${vendor}`);
  });
}

test("a Cloud plan connects to Cloud by default, signing in here", () => {
  const markup = render("vercel_token_pass");
  expect(pressed(markup)).toBe("Cloud");
  expect(shown(markup)).toContain("Token Pass Key");
  expect(shown(markup)).not.toContain("dari accounts subscription connect");
});
