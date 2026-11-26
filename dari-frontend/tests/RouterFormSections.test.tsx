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

const { RouterAdvancedSettings, RouterResetMinHoursField, RouterRoutingSection } = await import(
  "../src/components/RouterFormSections"
);

test("advanced settings collapse runtime options", () => {
  const markup = renderToStaticMarkup(
    <RouterAdvancedSettings
      idPrefix="router-test"
      primaryRetries={1}
      onPrimaryRetriesChange={() => {}}
      resetMinHours={24}
      onResetMinHoursChange={() => {}}
      speculativeRouting={true}
      onSpeculativeRoutingChange={() => {}}
      sessionPinning={false}
      onSessionPinningChange={() => {}}
      nativeCompaction={false}
      onNativeCompactionChange={() => {}}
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
  expect(markup).toContain("Banked Reset Threshold (Hours)");
  expect(markup).toContain("Speculative Routing");
  expect(markup).toContain("Pin Model Per Session");
  expect(markup).toContain("Each subagent is routed on its own when it starts");
  expect(markup).toContain("Image Capability Filtering");
  expect(markup).toContain("Impute Missing Scores");
  expect(markup).toContain("Dari picks the relevant evals for each request automatically.");
  expect(markup).toContain("Allow Long Context");
  expect(markup).toContain("Off by default");
  expect(markup).toContain("entire request");
});

test("the banked reset threshold sends whole, non-negative hours", () => {
  const sent: number[] = [];
  const field = RouterResetMinHoursField({ value: 24, onValueChange: (next) => sent.push(next) });
  let input: { value: number; min: number; onChange: (event: unknown) => void } | null = null;
  const visit = (node: unknown): void => {
    if (Array.isArray(node)) return node.forEach(visit);
    if (!node || typeof node !== "object" || !("props" in node)) return;
    const props = (node as { props: Record<string, unknown> }).props;
    if (props.type === "number") input = props as unknown as typeof input;
    visit(props.children);
  };
  visit(field);

  expect(input!.value).toBe(24);
  expect(input!.min).toBe(0);
  for (const value of ["6", "0", "-3", "2.7", ""]) {
    input!.onChange({ target: { value } });
  }
  expect(sent).toEqual([6, 0, 0, 2, 0]);
});

function renderRoutingSection(rules: number) {
  return renderToStaticMarkup(
    <RouterRoutingSection
      models={["openai/gpt-5.5"]}
      modelGroups={null}
      modelThinkingLevels={{ "openai/gpt-5.5": ["high"] }}
      roleModels={{ main: "openai/gpt-5.5", subagent: null }}
      onRoleModelsChange={() => {}}
      rolePrompts={{ main: null, subagent: null }}
      onRolePromptsChange={() => {}}
      custom={{
        rules: Array.from({ length: rules }, () => ({
          when: "planning",
          use: "openai/gpt-5.5",
          thinkingLevel: "auto" as const,
        })),
      }}
      onCustomChange={() => {}}
      disabled={false}
    />,
  );
}

test("routing shows role rules and collapses instructions when there are none", () => {
  const markup = renderRoutingSection(0);

  expect(markup).toContain("Role Rules");
  expect(markup).toContain("Main Model");
  expect(markup).toContain("Subagents Model");
  expect(markup).toContain("Main Prompt");
  expect(markup).toContain("Background work such as compaction gets neither");
  expect(markup).toContain("Routing Instructions");
  expect(markup).toContain('aria-expanded="false"');
  expect(markup).not.toContain("Instruction 1 Model");
  expect(markup).not.toContain("Dari Router");
});

test("routing expands instructions when the router already has them", () => {
  const markup = renderRoutingSection(1);

  expect(markup).toContain('aria-expanded="true"');
  expect(markup).toContain("Instruction 1 Model");
  expect(markup).not.toContain("Fallback");
});
