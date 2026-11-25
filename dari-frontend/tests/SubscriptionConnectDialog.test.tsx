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

const { SubscriptionConnectDialog } = await import("../src/components/SubscriptionConnectDialog");

function render(provider: "anthropic_claude_code" | "openai_codex") {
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
const shown = (markup: string) => markup.replace(/<[^>]+>/g, "");

const pressed = (markup: string) => markup.match(/aria-pressed="true"[^>]*>([^<]+)</)?.[1];

test("a Claude Code plan connects on this computer by default, with the CLI", () => {
  const markup = render("anthropic_claude_code");
  expect(pressed(markup)).toBe("On This Computer");
  expect(shown(markup)).toContain("dari accounts subscription connect claude-code --on computer");
  expect(markup).toContain("This window updates when the plan appears.");
  expect(markup).not.toContain("Continue To Anthropic");
});

test("other plans connect on Dari by default, signing in here", () => {
  const markup = render("openai_codex");
  expect(pressed(markup)).toBe("On Dari");
  expect(markup).toContain("Continue To OpenAI");
  expect(shown(markup)).not.toContain("dari accounts subscription connect");
});
