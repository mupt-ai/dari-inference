import { expect, mock, test } from "bun:test";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";

const routerCustomRules = await import("../src/lib/routerCustomRules");
const routerEvalPresets = await import("../src/lib/routerEvalPresets");
const routerModelSuggestions = await import("../src/lib/routerModelSuggestions");
const routerModels = await import("../src/routes/routerModels");

mock.module("@/components/EvalFormSections", () => ({
  HelpTooltip: ({ children }: { children: ReactNode }) => <>{children}</>,
}));
mock.module("@/components/RouterEvalChecklist", () => ({
  RouterEvalChecklist: () => null,
}));
mock.module("@/components/RouterModelChecklist", () => ({
  RouterModelChecklist: () => null,
}));
mock.module("@/components/ui/button", () => ({
  Button: ({ children }: { children: ReactNode }) => <button>{children}</button>,
}));
mock.module("@/components/ui/dropdown-select", () => ({
  DropdownSelect: ({ ariaLabel }: { ariaLabel: string }) => <span>{ariaLabel}</span>,
}));
mock.module("@/components/ui/input", () => ({
  Input: () => <input />,
}));
mock.module("@/components/ui/separator", () => ({
  Separator: () => <hr />,
}));
mock.module("@/lib/routerCustomRules", () => routerCustomRules);
mock.module("@/lib/routerEvalPresets", () => routerEvalPresets);
mock.module("@/lib/routerModelSuggestions", () => routerModelSuggestions);
mock.module("@/routes/routerModels", () => routerModels);

const { RouterRoutingSection, RouterWorkloadPresetPicker } = await import(
  "../src/components/RouterFormSections"
);

function renderRoutingSection(models: string[]): string {
  return renderToStaticMarkup(
    <RouterRoutingSection
      primaryRetries={1}
      onPrimaryRetriesChange={() => {}}
      modelFallbackEnabled={true}
      onModelFallbackEnabledChange={() => {}}
      fallbackRequiresDifferentProvider={true}
      onFallbackRequiresDifferentProviderChange={() => {}}
      speculativeRouting={true}
      onSpeculativeRoutingChange={() => {}}
      personalOAuthEnabled={true}
      onPersonalOAuthEnabledChange={() => {}}
      personalOAuthFallbackEnabled={false}
      onPersonalOAuthFallbackEnabledChange={() => {}}
      imageCapabilityFiltering={true}
      onImageCapabilityFilteringChange={() => {}}
      models={models}
      modelGroups={null}
      strategy="slm"
      onStrategyChange={() => {}}
      modelThinkingLevels={{}}
      custom={routerCustomRules.defaultCustomFormState()}
      onCustomChange={() => {}}
      disabled={false}
    />,
  );
}

test("shows personal subscription controls for Anthropic routers", () => {
  const markup = renderRoutingSection(["anthropic/claude-opus-5"]);

  expect(markup).toContain("Use Personal Subscriptions");
  expect(markup).toContain("Use Router Credential As Fallback");
});

test("hides personal subscription controls without a supported model owner", () => {
  const markup = renderRoutingSection(["zai-org/GLM-5.3-Flash"]);

  expect(markup).not.toContain("Use Personal Subscriptions");
  expect(markup).not.toContain("Use Router Credential As Fallback");
});

test("renders workloads as a compact control with an explicit custom state", () => {
  const markup = renderToStaticMarkup(
    <RouterWorkloadPresetPicker
      value={null}
      onChange={() => {}}
      onCustom={() => {}}
    />,
  );

  expect(markup).toContain("Visual / Computer Use");
  expect(markup).toContain("Custom");
  expect(markup).not.toContain("Choose A Starting Workload");
  expect(markup).not.toContain("What Shape Is Your Work?");
});
