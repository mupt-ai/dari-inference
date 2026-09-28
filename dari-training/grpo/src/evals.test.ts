import { describe, expect, it } from "vitest";

import { parseEvalsFile } from "./evals.js";

const swebench = {
  name: "SWE-bench Verified",
  description: "Percent of real GitHub issues resolved by an agent.",
  min: 0,
  max: 100,
  scores: { "anthropic/claude-sonnet-4-6": 72.4, "openai/gpt-5:high": 70.1 },
};

describe("evals file", () => {
  it("passes raw scores and descriptions through untouched", () => {
    expect(parseEvalsFile([swebench])).toEqual([
      {
        id: "eval_swe_bench_verified",
        name: "SWE-bench Verified",
        description: "Percent of real GitHub issues resolved by an agent.",
        min_score: 0,
        max_score: 100,
        scores: [
          { model_id: "anthropic/claude-sonnet-4-6", score: 72.4, thinking_level: null },
          { model_id: "openai/gpt-5", score: 70.1, thinking_level: "high" },
        ],
      },
    ]);
  });

  it("rejects evals the policy could misread", () => {
    expect(() => parseEvalsFile([])).toThrow("non-empty JSON array");
    expect(() => parseEvalsFile([{ ...swebench, description: "" }])).toThrow("description");
    expect(() => parseEvalsFile([{ ...swebench, min: 100, max: 0 }])).toThrow("min < max");
    expect(() => parseEvalsFile([{ ...swebench, scores: { "openai/gpt-5": 101 } }])).toThrow(
      "outside 0–100",
    );
    expect(() => parseEvalsFile([{ ...swebench, scores: { "gpt-5": 50 } }])).toThrow(
      "<provider>/<model>",
    );
    expect(() => parseEvalsFile([{ ...swebench, scores: { "openai/gpt-5:turbo": 50 } }])).toThrow(
      "unknown reasoning effort turbo",
    );
    expect(() => parseEvalsFile([{ ...swebench, scores: {} }])).toThrow("must not be empty");
    expect(() => parseEvalsFile([swebench, swebench])).toThrow("Duplicate eval name");
  });
});
