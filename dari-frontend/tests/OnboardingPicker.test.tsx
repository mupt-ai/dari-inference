import { expect, mock, test } from "bun:test";
import { renderToStaticMarkup } from "react-dom/server";

const utils = await import("../src/lib/utils");
mock.module("@/lib/utils", () => utils);

const { OnboardingPicker } = await import(
  "../src/components/onboarding/OnboardingPicker"
);
import { AGENT_TOOLS, SNIPPET_LANGUAGES } from "../src/components/onboarding/onboardingConfig";

test("both pickers use the same selection, focus and sizing treatment", () => {
  for (const items of [AGENT_TOOLS, SNIPPET_LANGUAGES]) {
    const html = renderToStaticMarkup(<OnboardingPicker items={items} value={items[1].value} ariaLabel="Picker" onChange={() => {}} />);
    expect(html).toContain('role="group"');
    expect(html.match(/aria-pressed="true"/g)).toHaveLength(1);
    expect(html.match(/aria-pressed="false"/g)).toHaveLength(2);
    expect(html.match(/px-3 py-1.5/g)).toHaveLength(3);
    expect(html.match(/focus-visible:ring-ring/g)).toHaveLength(3);
  }
});
