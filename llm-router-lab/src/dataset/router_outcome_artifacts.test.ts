import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { OfficialOutcomeReader } from "./router_outcome_artifacts.js";
import type { RouterDatasetDecision } from "./router_sft_dataset.js";

const decision: RouterDatasetDecision = {
  decisionId: "task--turn-001",
  taskId: "task",
  turn: 1,
  contextPath: "context.json.gz",
  candidates: [
    { model: { provider: "p", model: "a" }, pathId: "a" },
    { model: { provider: "p", model: "b" }, pathId: "b" },
    { model: { provider: "p", model: "c" }, pathId: "c" },
  ],
  label: { labelStatus: "usable", passingModels: [] },
};

let runDir: string;

beforeEach(async () => {
  runDir = await mkdtemp(join(tmpdir(), "router-outcomes-"));
});

afterEach(async () => {
  await rm(runDir, { recursive: true, force: true });
});

describe("OfficialOutcomeReader", () => {
  it("prefers grades, falls back to completed parsed results, and ignores model errors", async () => {
    const resultDir = join(runDir, "tasks", "task", "result");
    await mkdir(resultDir, { recursive: true });
    await writeFile(join(resultDir, "paths.jsonl"), [
      { pathId: "a", status: "completed", test: { passed: true } },
      { pathId: "b", status: "completed", test: { passed: false } },
      { pathId: "c", status: "model_error" },
    ].map((row) => JSON.stringify(row)).join("\n") + "\n");
    const gradePath = join(resultDir, "debug", "paths", "a", "test");
    await mkdir(gradePath, { recursive: true });
    await writeFile(join(gradePath, "grade.json"), JSON.stringify({ kind: "sandbox_test_grade", gradedPassed: true }));

    const reader = new OfficialOutcomeReader();
    expect(reader.collect({ sourceRunDir: runDir, sourceDecision: decision })).toEqual(new Map([
      ["p/a:xhigh", [true]],
      ["p/b:xhigh", [false]],
    ]));
    expect(reader.stats).toEqual({ directGrades: 1, parsedResultFallbacks: 1, unavailable: 1 });
  });

  it("rejects disagreement between the grade and parsed result", async () => {
    const resultDir = join(runDir, "tasks", "task", "result");
    await mkdir(join(resultDir, "debug", "paths", "a", "test"), { recursive: true });
    await writeFile(
      join(resultDir, "paths.jsonl"),
      JSON.stringify({ pathId: "a", status: "completed", test: { passed: false } }) + "\n",
    );
    await writeFile(
      join(resultDir, "debug", "paths", "a", "test", "grade.json"),
      JSON.stringify({ kind: "sandbox_test_grade", gradedPassed: true }),
    );

    expect(() => new OfficialOutcomeReader().collect({ sourceRunDir: runDir, sourceDecision: decision }))
      .toThrow("Official grade disagrees with parsed result");
  });
});
