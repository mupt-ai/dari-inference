import { expect, mock, test } from "bun:test";
import type {
  ButtonHTMLAttributes,
  InputHTMLAttributes,
  ReactNode,
} from "react";
import { renderToStaticMarkup } from "react-dom/server";

import type { RouterModelGroup } from "../src/lib/auth";

mock.module("@/components/ui/button", () => ({
  Button: (props: ButtonHTMLAttributes<HTMLButtonElement>) => (
    <button {...props} />
  ),
}));

mock.module("@/components/ui/dropdown-select", () => ({
  DropdownSelect: ({
    ariaLabel,
    options,
  }: {
    ariaLabel: string;
    options: { value: string; label: ReactNode }[];
  }) => (
    <button aria-label={ariaLabel}>
      {options.map((option) => (
        <span key={option.value}>{option.label}</span>
      ))}
    </button>
  ),
}));

mock.module("@/components/ui/input", () => ({
  Input: (props: InputHTMLAttributes<HTMLInputElement>) => <input {...props} />,
}));

mock.module("@/components/EvalFormSections", () => ({
  HelpTooltip: ({ children }: { children: ReactNode }) => (
    <span>{children}</span>
  ),
}));

const actualReasoning = await import("../src/lib/reasoning");
mock.module("@/lib/reasoning", () => actualReasoning);

const actualOverrides = await import("../src/lib/routerOutputTokenOverrides");
mock.module("@/lib/routerOutputTokenOverrides", () => actualOverrides);

const actualRouterModels = await import("../src/routes/routerModels");
mock.module("@/routes/routerModels", () => actualRouterModels);

const { OutputTokenOverridesEditor, RouterOutputTokenOverridesField } =
  await import("../src/components/RouterOutputTokenOverrides");

const groups: RouterModelGroup[] = [
  {
    provider: "openai",
    provider_label: "OpenAI",
    models: [
      {
        id: "openai/gpt-5.5",
        provider: "openai",
        display_name: "GPT-5.5",
        cost: { input: 1, output: 8 },
        supported_thinking_levels: ["off", "low", "high"],
        average_output_tokens: { off: 99, low: 236, high: 260 },
      },
    ],
  },
  {
    provider: "acme",
    provider_label: "ACME",
    custom: true,
    models: [
      {
        id: "acme/qwen3-coder",
        provider: "acme",
        display_name: "Qwen3 Coder",
        cost: { input: 0.2, output: 0.8 },
        custom: true,
      },
    ],
  },
];

test("field starts collapsed even when overrides exist", () => {
  const markup = renderToStaticMarkup(
    <RouterOutputTokenOverridesField
      models={["openai/gpt-5.5"]}
      modelGroups={groups}
      modelThinkingLevels={{ "openai/gpt-5.5": ["off", "high"] }}
      value={{ "openai/gpt-5.5": { high: 900 } }}
      onChange={() => {}}
    />,
  );

  expect(markup).toContain("Advanced");
  expect(markup).toContain('aria-expanded="false"');
  expect(markup).not.toContain("Per-Step Predicted Output Tokens");
});

test("editor renders override rows with catalog placeholders and dashes", () => {
  const markup = renderToStaticMarkup(
    <OutputTokenOverridesEditor
      models={["openai/gpt-5.5", "acme/qwen3-coder"]}
      modelGroups={groups}
      modelThinkingLevels={{
        "openai/gpt-5.5": ["off", "high"],
        "acme/qwen3-coder": ["off"],
      }}
      value={{ "openai/gpt-5.5": { high: 900 } }}
      onChange={() => {}}
    />,
  );

  // Overridden cell carries the value; untouched enabled cell shows the
  // catalog default as placeholder.
  expect(markup).toContain('value="900"');
  expect(markup).toContain('placeholder="99"');
  // Levels disabled on this router render as an em dash, not an input.
  expect(markup).toContain("—");
  // The remaining model is offered by the add picker, with its full id.
  expect(markup).toContain('aria-label="Add Model Override"');
  expect(markup).toContain("acme/qwen3-coder");
});

test("editor custom model cells have no catalog placeholder", () => {
  const markup = renderToStaticMarkup(
    <OutputTokenOverridesEditor
      models={["acme/qwen3-coder"]}
      modelGroups={groups}
      modelThinkingLevels={{ "acme/qwen3-coder": ["off"] }}
      value={{ "acme/qwen3-coder": {} }}
      onChange={() => {}}
    />,
  );

  expect(markup).toContain("Qwen3 Coder");
  expect(markup).toContain('placeholder="—"');
});
