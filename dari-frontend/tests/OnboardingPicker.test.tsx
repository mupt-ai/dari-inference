import { expect, mock, test } from "bun:test";
import { renderToStaticMarkup } from "react-dom/server";

const utils = await import("../src/lib/utils");
mock.module("@/lib/utils", () => utils);

const { OnboardingPicker } = await import(
  "../src/components/onboarding/OnboardingPicker"
);
import { AGENT_TOOLS } from "../src/components/onboarding/onboardingConfig";

test("marks only the selected picker item as pressed", () => {
  const html = renderToStaticMarkup(<OnboardingPicker items={AGENT_TOOLS} value={AGENT_TOOLS[1].value} ariaLabel="Picker" onChange={() => {}} />);
  expect(html).toContain('role="group"');
  expect(html.match(/aria-pressed="true"/g)).toHaveLength(1);
  expect(html.match(/aria-pressed="false"/g)).toHaveLength(AGENT_TOOLS.length - 1);
});
