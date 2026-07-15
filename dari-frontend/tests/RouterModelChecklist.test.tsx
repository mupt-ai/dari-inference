import { expect, mock, test } from "bun:test";
import type { InputHTMLAttributes } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import type { RouterModelGroup } from "../src/lib/auth";

mock.module("@/components/ui/checkbox", () => ({
  Checkbox: (props: InputHTMLAttributes<HTMLInputElement>) => (
    <input type="checkbox" {...props} />
  ),
}));

mock.module("@/components/ui/dropdown-select", () => ({
  DropdownSelect: ({ ariaLabel }: { ariaLabel: string }) => (
    <button aria-label={ariaLabel}>Filter</button>
  ),
}));

mock.module("@/components/ui/input", () => ({
  Input: (props: InputHTMLAttributes<HTMLInputElement>) => <input {...props} />,
}));

mock.module("@/lib/utils", () => ({
  cn: (...values: unknown[]) => values.filter(Boolean).join(" "),
}));

const actualReasoning = await import("../src/lib/reasoning");
mock.module("@/lib/reasoning", () => actualReasoning);

const actualRouterModels = await import("../src/routes/routerModels");
mock.module("@/routes/routerModels", () => actualRouterModels);

const groups: RouterModelGroup[] = [
  {
    provider: "openai",
    provider_label: "OpenAI",
    models: [
      {
        id: "openai/gpt-5.6-terra",
        provider: "openai",
        display_name: "GPT-5.6 Terra",
        supported_thinking_levels: ["medium", "high", "max"],
        supports_fast_mode: true,
        cost: {
          input: 2.5,
          cached_input: 0.25,
          output: 15,
        },
        fast_mode_cost: {
          input: 5,
          cached_input: 0.5,
          output: 30,
        },
      },
    ],
  },
];

test("places Fast Mode before Provider and swaps the displayed model prices", async () => {
  const { RouterModelChecklist } = await import(
    "../src/components/RouterModelChecklist"
  );
  const render = (fastModels: string[]): string =>
    renderToStaticMarkup(
      <RouterModelChecklist
        groups={groups}
        value={{ "openai/gpt-5.6-terra": ["medium", "high", "max"] }}
        onChange={() => undefined}
        fastModels={fastModels}
        onFastModelsChange={() => undefined}
      />,
    );
  const standard = render([]);
  const fast = render(["openai/gpt-5.6-terra"]);

  expect(fast.indexOf(">Fast</th>")).toBeLessThan(
    fast.indexOf(">Provider</th>"),
  );
  expect(fast).toContain('aria-label="Disable Fast Mode for GPT-5.6 Terra"');
  expect(fast).toContain("$5");
  expect(fast).toContain("$0.5");
  expect(fast).toContain("$30");
  expect(fast).not.toContain("$2.5");
  expect(fast).not.toContain("$0.25");
  expect(fast).not.toContain("$15");

  expect(standard).toContain('aria-label="Enable Fast Mode for GPT-5.6 Terra"');
  expect(standard).toContain("$2.5");
  expect(standard).toContain("$0.25");
  expect(standard).toContain("$15");
});
