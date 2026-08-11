import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import { isRetryableGitPrepareFailure } from "../../adapters/swebench/swebench_clone.js";
import {
  fetchSwebenchRowsFromHf,
  fetchTaskRowsByInstanceIdFromHf,
  parseTaskRows,
} from "../../adapters/swebench/swebench_rows.js";
import {
  assertForceRemovableOutputDirectory,
  formatSwebenchPrompt,
  validateSetupCommands,
} from "./prepare-task.js";

async function jsonResponse(payload: unknown): Promise<Response> {
  return new Response(JSON.stringify(payload), { status: 200 });
}

async function requestedOffset(input: string | URL | Request): Promise<number> {
  const url = new URL(String(input));
  return Number(url.searchParams.get("offset") ?? 0);
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("SWE-bench bundle prep helpers", () => {
  it("parses local task JSON, arrays, and JSONL", () => {
    expect(parseTaskRows('{"instance_id":"one"}')).toEqual([{ instance_id: "one" }]);
    expect(parseTaskRows('[{"instance_id":"one"},{"instance_id":"two"}]')).toEqual([{ instance_id: "one" }, { instance_id: "two" }]);
    expect(parseTaskRows('{"instance_id":"one"}\n{"instance_id":"two"}')).toEqual([{ instance_id: "one" }, { instance_id: "two" }]);
  });

  it("keeps setup out of task bundles", () => {
    expect(validateSetupCommands([], false)).toEqual([]);
    expect(validateSetupCommands([], true)).toEqual([]);
    expect(() => validateSetupCommands(["python -m pip install -e ."], false)).toThrow("bake setup into the runtime image");
  });

  it("accepts current and legacy bundle markers for forced replacement", async () => {
    for (const [markerFile, markerText] of [
      [".dari-training-swebench-bundle", "dari-training swebench bundle\n"],
      [".router-lab-swebench-bundle", "llm-router-lab swebench bundle\n"],
    ] as const) {
      const outDir = await mkdtemp(join(tmpdir(), "dari-training-bundle-"));
      try {
        await writeFile(join(outDir, markerFile), markerText, "utf8");
        await expect(assertForceRemovableOutputDirectory(outDir)).resolves.toBeUndefined();
      } finally {
        await rm(outDir, { recursive: true, force: true });
      }
    }
  });

  it("classifies transient git prepare failures for retry", () => {
    expect(
      isRetryableGitPrepareFailure(
        new Error(
          "git checkout failed with exit 128\nfatal: unable to access 'https://github.com/astropy/astropy.git/': Recv failure: Operation timed out\nfatal: could not fetch e69de29bb2d1d6434b8b29ae775ad8c2e48c5391 from promisor remote",
        ),
      ),
    ).toBe(true);
    expect(isRetryableGitPrepareFailure(new Error("fatal: reference is not a tree: deadbeef"))).toBe(false);
  });

  it("fetches selected Hugging Face instance ids with a single dataset scan", async () => {
    const offsets: number[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: string | URL | Request) => {
        const offset = await requestedOffset(input);
        offsets.push(offset);
        const rows = offset === 0 ? [{ row: { instance_id: "one" } }, { row: { instance_id: "two" } }] : [];
        return jsonResponse({ rows, num_rows_total: 2 });
      }),
    );

    const rows = await fetchTaskRowsByInstanceIdFromHf({
      dataset: "dataset",
      config: "default",
      split: "test",
      instanceIds: ["two", "one"],
    });

    expect(offsets).toEqual([0]);
    expect(rows.map((row) => row.instance_id)).toEqual(["two", "one"]);
  });

  it("paginates Hugging Face rows by returned page length", async () => {
    const offsets: number[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: string | URL | Request) => {
        const offset = await requestedOffset(input);
        offsets.push(offset);
        return jsonResponse({ rows: [{ row: { instance_id: `task-${offset}` } }], num_rows_total: 3 });
      }),
    );

    const rows = await fetchSwebenchRowsFromHf({ dataset: "dataset", config: "default", split: "test", offset: 0, limit: 3 });

    expect(offsets).toEqual([0, 1, 2]);
    expect(rows.map((row) => row.instance_id)).toEqual(["task-0", "task-1", "task-2"]);
  });

  it("renders the agent-visible prompt without hidden test metadata", () => {
    const prompt = formatSwebenchPrompt("Fix the bug");

    expect(prompt).toContain("<issue>\nFix the bug\n</issue>");
    expect(prompt).toContain("Do not edit, add, or delete tests");
    expect(prompt).not.toContain("FAIL_TO_PASS");
    expect(prompt).not.toContain("test_patch");
  });
});
