import { access, mkdir, mkdtemp, readFile, readdir, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import type { JsonObject } from "../types.js";
import { writeGrpoEvalArtifacts } from "./evalArtifacts.js";
import { createEvalCatalogSnapshot } from "./evalPermutation.js";

function snapshot() {
  return createEvalCatalogSnapshot({
    routerId: "rtr_test",
    capturedAt: "2026-07-14T00:00:00Z",
    catalog: [],
  });
}

describe("GRPO eval artifacts", () => {
  it("publishes the catalog and groups together through a staged directory", async () => {
    const root = await mkdtemp(join(tmpdir(), "grpo-eval-artifacts-"));
    const outDir = join(root, "run", "evals");
    try {
      const paths = await writeGrpoEvalArtifacts({
        outDir,
        snapshot: snapshot(),
        groups: [{ schemaVersion: 1, kind: "grpo_eval_group", groupIndex: 0 }],
      });

      expect(JSON.parse(await readFile(paths.snapshotPath, "utf8"))).toMatchObject({
        kind: "grpo_public_eval_catalog_snapshot",
        routerId: "rtr_test",
      });
      expect(
        JSON.parse((await readFile(paths.groupsPath, "utf8")).trim()),
      ).toMatchObject({ kind: "grpo_eval_group", groupIndex: 0 });
      expect(await readdir(join(root, "run"))).toEqual(["evals"]);
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it("refuses to replace an existing run snapshot", async () => {
    const root = await mkdtemp(join(tmpdir(), "grpo-eval-artifacts-"));
    const outDir = join(root, "evals");
    const markerPath = join(outDir, "keep.txt");
    try {
      await mkdir(outDir);
      await writeFile(markerPath, "existing\n", "utf8");

      await expect(
        writeGrpoEvalArtifacts({ outDir, snapshot: snapshot(), groups: [] }),
      ).rejects.toThrow("output directory already exists");
      expect(await readFile(markerPath, "utf8")).toBe("existing\n");
      expect(await readdir(outDir)).toEqual(["keep.txt"]);
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it("serializes every artifact before creating the output directory", async () => {
    const root = await mkdtemp(join(tmpdir(), "grpo-eval-artifacts-"));
    const outDir = join(root, "evals");
    try {
      await expect(
        writeGrpoEvalArtifacts({
          outDir,
          snapshot: snapshot(),
          groups: [{ invalid: 1n } as unknown as JsonObject],
        }),
      ).rejects.toThrow();
      await expect(access(outDir)).rejects.toMatchObject({ code: "ENOENT" });
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });
});
