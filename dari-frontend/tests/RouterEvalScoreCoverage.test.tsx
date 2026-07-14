import { expect, mock, test } from "bun:test";
import { renderToStaticMarkup } from "react-dom/server";

mock.module("@/hooks/useEvalScoreCoverage", () => ({
  useEvalScoreCoverage: () => ({ scoreCoverage: {}, error: null }),
}));
mock.module("@/lib/evalScoreCoverage", () => ({
  missingEvalScoreCoverage: () => [],
}));
mock.module("@/lib/reasoning", () => ({
  thinkingLevelLabel: (level: string) =>
    ({ low: "Low", high: "High" })[level] ?? level,
}));
mock.module("@/routes/routerModels", () => ({
  shortModelName: (modelId: string) => modelId.split("/").at(-1) ?? modelId,
}));

test("renders missing model and thinking-level score coverage", async () => {
  const { RouterEvalScoreCoverageWarning } = await import(
    "../src/components/RouterEvalScoreCoverage"
  );
  const html = renderToStaticMarkup(
    <RouterEvalScoreCoverageWarning
      missingCoverage={[
        {
          evalId: "evl_reasoning",
          models: [
            {
              modelId: "openai/gpt-5.5",
              modelHasScores: true,
              thinkingLevels: ["low", "high"],
            },
            {
              modelId: "fireworks/qwen-coder",
              modelHasScores: false,
              thinkingLevels: ["medium"],
            },
          ],
        },
      ]}
      evalNames={{ evl_reasoning: "Reasoning Bench" }}
    />,
  );

  expect(html).toContain("Missing Eval Score Coverage");
  expect(html).toContain("Reasoning Bench");
  expect(html).toContain("gpt-5.5");
  expect(html).toContain("Missing Low, High");
  expect(html).toContain("qwen-coder");
  expect(html).toContain("No Model Scores");
  expect(html).toContain("generic “Any” score");
});

test("does not render when every enabled combination has coverage", async () => {
  const { RouterEvalScoreCoverageWarning } = await import(
    "../src/components/RouterEvalScoreCoverage"
  );
  expect(
    renderToStaticMarkup(
      <RouterEvalScoreCoverageWarning missingCoverage={[]} evalNames={{}} />,
    ),
  ).toBe("");
});
