import { expect, mock, test } from "bun:test";
import { renderToStaticMarkup } from "react-dom/server";

mock.module("@/components/ui/dialog-classes", () => ({
  DIALOG_OVERLAY_CLASS: "",
  DIALOG_CONTENT_CLASS: "",
}));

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

const actualRouterModels = await import("../src/routes/routerModels");
mock.module("@/routes/routerModels", () => actualRouterModels);

const missingCoverage = [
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
] as const;

test("renders a compact coverage summary with counts", async () => {
  const { RouterEvalScoreCoverageWarning } = await import(
    "../src/components/RouterEvalScoreCoverage"
  );
  const html = renderToStaticMarkup(
    <RouterEvalScoreCoverageWarning
      missingCoverage={missingCoverage}
      evalNames={{ evl_reasoning: "Reasoning Bench" }}
    />,
  );

  expect(html).toContain("Missing Eval Score Coverage");
  expect(html).toContain("1 Eval, 2 Models");
});

test("details list missing model and thinking-level score coverage", async () => {
  const { RouterEvalScoreCoverageDetails } = await import(
    "../src/components/RouterEvalScoreCoverage"
  );
  const html = renderToStaticMarkup(
    <RouterEvalScoreCoverageDetails
      missingCoverage={missingCoverage}
      evalNames={{ evl_reasoning: "Reasoning Bench" }}
    />,
  );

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
