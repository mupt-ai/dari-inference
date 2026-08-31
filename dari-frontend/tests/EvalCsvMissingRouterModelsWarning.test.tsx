import { expect, mock, test } from "bun:test";
import { renderToStaticMarkup } from "react-dom/server";

const actualReasoning = await import("../src/lib/reasoning");
mock.module("@/lib/reasoning", () => actualReasoning);

const { EvalCsvMissingRouterModelsWarning } = await import(
  "../src/components/EvalCsvMissingRouterModelsWarning"
);

test("renders missing router model warnings without blocking import", () => {
  const html = renderToStaticMarkup(
    <EvalCsvMissingRouterModelsWarning
      missingModels={[
        {
          id: "openai/gpt-5.5",
          displayName: "GPT 5.5",
          thinkingLevels: ["medium", "high"],
        },
      ]}
    />
  );

  expect(html).toContain("Missing Router Model Scores");
  expect(html).toContain("GPT 5.5");
  expect(html).toContain("openai/gpt-5.5");
  expect(html).toContain("score coverage for 1 router-available model");
  expect(html).toContain("Medium, High");
  expect(html.match(/GPT 5.5/g)).toHaveLength(1);
});

test("does not render when all router models have score rows", () => {
  expect(
    renderToStaticMarkup(
      <EvalCsvMissingRouterModelsWarning missingModels={[]} />
    )
  ).toBe("");
});
