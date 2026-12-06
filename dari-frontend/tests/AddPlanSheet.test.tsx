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
  createProviderCredential: () => undefined,
  deleteProviderCredential: () => undefined,
  listCredentials: () => undefined,
  updateProviderCredential: () => undefined,
}));
const utils = await import("../src/lib/utils");
mock.module("@/lib/utils", () => utils);
mock.module("@/components/EvalFormSections", () => ({
  HelpTooltip: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));
const ui = await import("../src/components/link-ui");
mock.module("@/components/link-ui", () => ui);
const logo = await import("../src/components/ProviderLogo");
mock.module("@/components/ProviderLogo", () => logo);

const { AddPlanSheet } = await import("../src/components/AddPlanSheet");

// What the dialog shows, without its markup.
const shown = (markup: string) => markup.replace(/<[^>]+>/g, "").replaceAll("&#x27;", "'");

// Dari holds no subscription plans: every plan connects on the user's
// computer, with no Cloud choice and no sign-in here.
for (const [provider, cliName, vendor] of [
  ["anthropic_claude_code", "claude-code", "Anthropic"],
  ["openai_codex", "codex", "OpenAI"],
  ["xai_grok", "grok", "xAI"],
  ["meta_muse", "muse-code", "Meta"],
  ["opencode_go", "opencode-go", "OpenCode"],
  ["vercel_token_pass", "vercel-token-pass", "Vercel"],
] as const) {
  test(`a ${provider} plan connects only on the user's computer, with the CLI`, () => {
    const markup = renderToStaticMarkup(<AddPlanSheet provider={provider} onClose={() => {}} />);
    expect(markup).not.toContain("Cloud");
    expect(shown(markup)).toContain("Run this on your computer");
    expect(shown(markup)).toContain(`dari accounts subscription connect ${cliName}`);
    expect(markup).not.toContain(`Continue To ${vendor}`);
    expect(markup).not.toContain("<input");
  });
}

test("Add A Plan offers every plan kind, in order", () => {
  const text = shown(renderToStaticMarkup(<AddPlanSheet onClose={() => {}} />));
  const kinds = ["Codex", "Claude Code", "Grok", "Muse Code", "OpenCode Go", "Vercel Token Pass"];
  const at = kinds.map((kind) => text.indexOf(kind));
  expect(at).not.toContain(-1);
  expect(at).toEqual([...at].sort((left, right) => left - right));
});
