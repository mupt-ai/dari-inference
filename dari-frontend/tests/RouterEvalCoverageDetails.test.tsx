import { expect, mock, test } from "bun:test";
import { renderToStaticMarkup } from "react-dom/server";

const actualReasoning = await import("../src/lib/reasoning");
mock.module("@/lib/reasoning", () => actualReasoning);

const actualRouterModels = await import("../src/routes/routerModels");
mock.module("@/routes/routerModels", () => actualRouterModels);

const { RouterEvalCoverageDetails } = await import(
  "../src/components/RouterEvalCoverageDetails"
);

const missingCoverage = [
  {
    modelId: "openai/gpt-5.5",
    modelHasScores: true,
    thinkingLevels: ["low", "high"],
    imputableThinkingLevels: [] as const,
    knownLevels: ["medium", "max"] as const,
  },
  {
    modelId: "fireworks/qwen-coder",
    modelHasScores: false,
    thinkingLevels: ["medium"],
    imputableThinkingLevels: [] as const,
    knownLevels: [] as const,
  },
] as const;

test("lists missing model and thinking-level score coverage", () => {
  const html = renderToStaticMarkup(
    <RouterEvalCoverageDetails missing={missingCoverage} />,
  );

  expect(html).toContain("gpt-5.5");
  expect(html).toContain("has scores at Medium, Max");
  expect(html).toContain("missing Low, High");
  expect(html).toContain("qwen-coder");
  expect(html).toContain("no scores in this eval");
  expect(html).not.toContain("interpolated");
});

test("shows interpolated for imputable levels when imputation is enabled", () => {
  const html = renderToStaticMarkup(
    <RouterEvalCoverageDetails
      missing={[
        {
          modelId: "openai/gpt-5.5",
          modelHasScores: true,
          thinkingLevels: ["off", "max"],
          imputableThinkingLevels: ["medium"],
          knownLevels: ["low", "high"],
        },
      ]}
      imputationEnabled
    />,
  );

  expect(html).toContain("has scores at Low, High");
  expect(html).toContain("missing Off, Max");
  expect(html).toContain("Medium interpolated");
});

test("hides interpolated when imputation is disabled", () => {
  const html = renderToStaticMarkup(
    <RouterEvalCoverageDetails
      missing={[
        {
          modelId: "openai/gpt-5.5",
          modelHasScores: true,
          thinkingLevels: ["off", "max"],
          imputableThinkingLevels: ["medium"],
          knownLevels: ["low", "high"],
        },
      ]}
    />,
  );

  expect(html).toContain("missing Off, Max");
  expect(html).not.toContain("interpolated");
});
