import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import { isRetryableGitPrepareFailure } from "./swebench_clone.js";
import { fetchTaskRowsByInstanceIdFromHf } from "./swebench_rows.js";
import {
  assertForceRemovableOutputDirectory,
  formatSwebenchPrompt,
} from "./swebench_prepare.js";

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
  it("replaces only directories carrying the bundle marker", async () => {
    const outDir = await mkdtemp(join(tmpdir(), "dari-training-bundle-"));
    try {
      await expect(assertForceRemovableOutputDirectory(outDir)).rejects.toThrow("missing");
      await writeFile(join(outDir, ".dari-training-swebench-bundle"), "other\n", "utf8");
      await expect(assertForceRemovableOutputDirectory(outDir)).rejects.toThrow("invalid");
      await writeFile(join(outDir, ".dari-training-swebench-bundle"), "dari-training swebench bundle\n", "utf8");
      await expect(assertForceRemovableOutputDirectory(outDir)).resolves.toBeUndefined();
    } finally {
      await rm(outDir, { recursive: true, force: true });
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

  it("renders the agent-visible prompt without hidden test metadata", () => {
    const prompt = formatSwebenchPrompt("Fix the bug");

    expect(prompt).toContain("<issue>\nFix the bug\n</issue>");
    expect(prompt).toContain("Do not edit, add, or delete tests");
    expect(prompt).not.toContain("FAIL_TO_PASS");
    expect(prompt).not.toContain("test_patch");
  });
});
