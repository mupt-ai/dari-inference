import { expect, test } from "bun:test";
import { renderToStaticMarkup } from "react-dom/server";

import { EvalCsvMissingRouterModelsWarning } from "../src/components/EvalCsvMissingRouterModelsWarning";

test("renders missing router model warnings without blocking import", () => {
  const html = renderToStaticMarkup(
    <EvalCsvMissingRouterModelsWarning
      missingModels={[{ id: "openai/gpt-5.5", displayName: "GPT 5.5" }]}
    />
  );

  expect(html).toContain("Missing router model scores");
  expect(html).toContain("GPT 5.5");
  expect(html).toContain("openai/gpt-5.5");
  expect(html).toContain("source does not include it right now");
});

test("does not render when all router models have score rows", () => {
  expect(
    renderToStaticMarkup(
      <EvalCsvMissingRouterModelsWarning missingModels={[]} />
    )
  ).toBe("");
});
