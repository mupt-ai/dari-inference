import { expect, mock, test } from "bun:test";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";

const routerCustomRules = await import("../src/lib/routerCustomRules");
const routerModelSuggestions = await import("../src/lib/routerModelSuggestions");
const routerModels = await import("../src/routes/routerModels");

mock.module("@/components/EvalFormSections", () => ({
  HelpTooltip: ({ children }: { children: ReactNode }) => <>{children}</>,
}));
mock.module("@/components/RouterModelChecklist", () => ({
  RouterModelChecklist: () => null,
}));
mock.module("@/components/RouterOutputTokenOverrides", () => ({
  RouterOutputTokenOverridesField: () => null,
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
mock.module("@/lib/routerModelSuggestions", () => routerModelSuggestions);
mock.module("@/routes/routerModels", () => routerModels);

const { RouterAdvancedSettings } = await import(
  "../src/components/RouterFormSections"
);

test("advanced settings collapse runtime options and exclude personal subscriptions", () => {
  const markup = renderToStaticMarkup(
    <RouterAdvancedSettings
      idPrefix="router-test"
      primaryRetries={1}
      onPrimaryRetriesChange={() => {}}
      modelFallbackEnabled={true}
      onModelFallbackEnabledChange={() => {}}
      fallbackRequiresDifferentProvider={true}
      onFallbackRequiresDifferentProviderChange={() => {}}
      speculativeRouting={true}
      onSpeculativeRoutingChange={() => {}}
      imageCapabilityFiltering={true}
      onImageCapabilityFilteringChange={() => {}}
      evalScoreImputation={true}
      onEvalScoreImputationChange={() => {}}
      models={["anthropic/claude-opus-5"]}
      modelGroups={null}
      modelThinkingLevels={{}}
      outputTokenOverrides={{}}
      onOutputTokenOverridesChange={() => {}}
      disabled={false}
    />,
  );

  expect(markup).toContain("<details");
  expect(markup).toContain("Advanced Settings");
  expect(markup).toContain("Primary Retries");
  expect(markup).toContain("Speculative Routing");
  expect(markup).toContain("Image Capability Filtering");
  expect(markup).toContain("Impute Missing Scores");
  expect(markup).toContain("Dari picks the relevant evals for each request automatically.");
  expect(markup).toContain("Allow Long Context");
  expect(markup).toContain("Off by default");
  expect(markup).toContain("entire request");
  expect(markup).not.toContain("Use Personal Subscriptions");
});
