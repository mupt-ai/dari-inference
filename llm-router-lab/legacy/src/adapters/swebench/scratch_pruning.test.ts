import { existsSync } from "node:fs";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { pruneScratchArtifacts } from "./scratch_pruning.js";

let dir: string;

beforeEach(async () => {
  dir = await mkdtemp(join(tmpdir(), "llm-router-scratch-pruning-test-"));
});

afterEach(async () => {
  await rm(dir, { recursive: true, force: true });
});

describe("scratch pruning", () => {
  it("keeps result/debug by default so fork planning can restore baseline steps", async () => {
    const preparedDir = join(dir, "prepared");
    const resultDir = join(dir, "result");
    await mkdir(join(preparedDir, "repo", ".git"), { recursive: true });
    await mkdir(join(resultDir, "debug", "paths", "baseline"), { recursive: true });
    await mkdir(join(resultDir, "contexts", "baseline"), { recursive: true });
    await mkdir(join(resultDir, "dataset"), { recursive: true });
    await writeFile(join(preparedDir, "repo", "module.py"), "value = 1\n", "utf8");
    await writeFile(join(preparedDir, "oracle-task.json"), "{}\n", "utf8");
    await writeFile(join(resultDir, "debug", "paths", "baseline", "events.jsonl"), "{}\n", "utf8");
    await writeFile(join(resultDir, "contexts", "baseline", "turn-001.json.gz"), "kept", "utf8");
    await writeFile(join(resultDir, "dataset", "legacy.json"), "removed", "utf8");

    const result = await pruneScratchArtifacts({ preparedDir, resultDir });

    expect(result.scope).toBe("adapter_scratch");
    expect(result.removedPaths).toEqual(expect.arrayContaining([join(preparedDir, "repo"), join(resultDir, "dataset")]));
    expect(existsSync(join(preparedDir, "repo"))).toBe(false);
    // The oracle row stays: official verifier grading and reverify need it.
    expect(existsSync(join(preparedDir, "oracle-task.json"))).toBe(true);
    expect(existsSync(join(resultDir, "debug"))).toBe(true);
    expect(existsSync(join(resultDir, "dataset"))).toBe(false);
    expect(existsSync(join(resultDir, "contexts", "baseline", "turn-001.json.gz"))).toBe(true);
  });

  it("removes result/debug with full scope once fork passes are done", async () => {
    const preparedDir = join(dir, "prepared");
    const resultDir = join(dir, "result");
    await mkdir(join(preparedDir, "repo"), { recursive: true });
    await mkdir(join(resultDir, "debug", "paths", "baseline"), { recursive: true });
    await mkdir(join(resultDir, "contexts", "baseline"), { recursive: true });
    await writeFile(join(resultDir, "debug", "paths", "baseline", "events.jsonl"), "{}\n", "utf8");
    await writeFile(join(resultDir, "contexts", "baseline", "turn-001.json.gz"), "kept", "utf8");

    const result = await pruneScratchArtifacts({ preparedDir, resultDir, scope: "full" });

    expect(result.scope).toBe("full");
    expect(existsSync(join(resultDir, "debug"))).toBe(false);
    expect(existsSync(join(resultDir, "contexts", "baseline", "turn-001.json.gz"))).toBe(true);
  });
});
