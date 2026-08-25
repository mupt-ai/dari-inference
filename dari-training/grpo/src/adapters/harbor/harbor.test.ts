import { mkdtemp, mkdir, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import type { SandboxTestResult } from "../../agent/types.js";
import { runCommand } from "../../utils/process.js";
import { assertFrozenTaskSources } from "../../cli/swebench/run-state.js";
import type { RunGrpoOptions } from "../../cli/swebench/run-options.js";
import { harborRow, isHarborRow } from "./harbor_rows.js";
import { harborTestGrader, prepareHarborTaskBundle } from "./harbor_prepare.js";
import { interleaveTaskRows } from "./harbor_tasks.js";

function testResult(stdout: string): SandboxTestResult {
  return {
    command: "/bin/bash /eval.sh",
    exitCode: 0,
    passed: true,
    stdout,
    stderr: "",
    durationMs: 1,
  } as SandboxTestResult;
}

describe("harbor rows", () => {
  it("carries the source discriminant and pinned revision", () => {
    const row = harborRow("nextjs-1", "dari-ai/nextjs-selfbench", "abc123");
    expect(isHarborRow(row)).toBe(true);
    expect(row.instance_id).toBe("nextjs-1");
    expect(isHarborRow({ instance_id: "django__django-1" })).toBe(false);
  });

  it("rejects empty identifiers", () => {
    expect(() => harborRow("", "d", "r")).toThrow();
  });
});

describe("interleaveTaskRows", () => {
  it("spreads both sources proportionally without reordering either", () => {
    const swebench = ["s1", "s2", "s3"].map((id) => ({ instance_id: id }));
    const harbor = ["h1", "h2"].map((id) => harborRow(id, "d", "r"));
    const merged = interleaveTaskRows(swebench, harbor).map((row) => row["instance_id"]);
    expect(merged).toEqual(["s1", "h1", "s2", "h2", "s3"]);
  });

  it("keeps a single source unchanged", () => {
    const swebench = [{ instance_id: "s1" }, { instance_id: "s2" }];
    expect(interleaveTaskRows(swebench, []).map((row) => row["instance_id"])).toEqual([
      "s1",
      "s2",
    ]);
  });
});

describe("harborTestGrader", () => {
  const grade = harborTestGrader();

  it("trusts only the reward marker line", async () => {
    await expect(
      grade(testResult('noise\nHARBOR_REWARD_JSON {"reward": 1, "deterministic": 1}\n')),
    ).resolves.toBe(true);
    await expect(
      grade(testResult('HARBOR_REWARD_JSON {"reward": 0, "fail_to_pass": 0}\n')),
    ).resolves.toBe(false);
  });

  it("throws on missing or infrastructure-error markers", async () => {
    await expect(grade(testResult("tests ran but no marker"))).rejects.toThrow(
      "no reward marker",
    );
    await expect(
      grade(testResult('HARBOR_REWARD_JSON {"error":"missing_base_git"}')),
    ).rejects.toThrow("missing_base_git");
    await expect(
      grade(testResult('HARBOR_REWARD_JSON {"reward":"maybe"}')),
    ).rejects.toThrow("no 0/1 reward field");
  });
});

describe("assertFrozenTaskSources", () => {
  const options = {
    taskCount: 1,
    harborTaskCount: 1,
    harborDataset: "dari-ai/nextjs-selfbench",
    setsPerTask: 1,
  } as RunGrpoOptions;
  const swebench = { instance_id: "django__django-1" };
  const harbor = harborRow("nextjs-1", "dari-ai/nextjs-selfbench", "rev-a");

  it("accepts rows matching the frozen mix, dataset, and revision", () => {
    expect(() => assertFrozenTaskSources([swebench, harbor], options, "rev-a")).not.toThrow();
  });

  it("rejects a rewritten mix, foreign dataset, or drifted revision", () => {
    expect(() => assertFrozenTaskSources([swebench, swebench], options, "rev-a")).toThrow(
      "contain 0 Harbor task groups",
    );
    expect(() =>
      assertFrozenTaskSources(
        [swebench, harborRow("nextjs-1", "other/dataset", "rev-a")],
        options,
        "rev-a",
      ),
    ).toThrow("comes from other/dataset");
    expect(() => assertFrozenTaskSources([swebench, harbor], options, "rev-b")).toThrow(
      "pinned rev-b",
    );
  });
});

describe("prepareHarborTaskBundle", () => {
  let workDir: string;

  beforeEach(async () => {
    workDir = await mkdtemp(join(tmpdir(), "harbor-test-"));
  });

  afterEach(async () => {
    await rm(workDir, { recursive: true, force: true });
  });

  async function writeFixtureSource(): Promise<string> {
    const sourceDir = join(workDir, "source");
    await mkdir(join(sourceDir, "tests"), { recursive: true });
    await mkdir(join(sourceDir, "environment"), { recursive: true });
    await writeFile(join(sourceDir, "instruction.md"), "Fix the cookie bug.\n");
    await writeFile(join(sourceDir, "tests", "test.sh"), "#!/bin/bash\necho official verifier\n");
    await writeFile(join(sourceDir, "tests", "test.patch"), "diff --git a/x b/x\n");
    const repoSeed = join(workDir, "repo-seed");
    await mkdir(repoSeed, { recursive: true });
    await writeFile(join(repoSeed, "package.json"), "{}\n");
    await runCommand("tar", ["-czf", join(sourceDir, "environment", "repo.tar.gz"), "-C", repoSeed, "."]);
    return sourceDir;
  }

  it("materializes a valid bundle with the verifier outside the repo", async () => {
    const sourceDir = await writeFixtureSource();
    const preparedDir = join(workDir, "prepared");
    const bundle = await prepareHarborTaskBundle({
      taskId: "nextjs-1",
      sourceDir,
      preparedDir,
      imageId: "im-test123",
    });

    expect(bundle.id).toBe("nextjs-1");
    expect(bundle.task).toEqual({ environment: "task_bundle", taskId: "nextjs-1" });
    expect(bundle.runtime).toEqual({ image: "im-test123", workdir: "/app" });
    expect(bundle.prompt).toContain("Fix the cookie bug.");
    expect(bundle.prompt).toContain("do not commit");
    expect(bundle.testCommand).toBe("/bin/bash /eval.sh");
    const repoPackage = await readFile(join(preparedDir, "repo", "package.json"), "utf8");
    expect(repoPackage).toBe("{}\n");
    // The held-out verifier artifacts travel only inside the verify script.
    expect(bundle.verifyScript).toContain(
      Buffer.from("#!/bin/bash\necho official verifier\n").toString("base64"),
    );
    expect(bundle.verifyScript).toContain("HARBOR_REWARD_JSON");
    expect(bundle.verifyScript).toContain("/opt/selfbench/base.git");
    // Prep failures must grade as infrastructure errors, not reward 0.
    expect(bundle.verifyScript).toContain("set -euo pipefail");
    expect(bundle.verifyScript).toContain("verify_prep_failed");
    expect(bundle.verifyScript).toContain("trap - ERR");
  });

  it("reuses an unchanged bundle and rebuilds when the image changes", async () => {
    const sourceDir = await writeFixtureSource();
    const preparedDir = join(workDir, "prepared");
    const first = await prepareHarborTaskBundle({
      taskId: "nextjs-1",
      sourceDir,
      preparedDir,
      imageId: "im-test123",
    });
    const reused = await prepareHarborTaskBundle({
      taskId: "nextjs-1",
      sourceDir,
      preparedDir,
      imageId: "im-test123",
    });
    expect(reused.manifestPath).toBe(first.manifestPath);
    const rebuilt = await prepareHarborTaskBundle({
      taskId: "nextjs-1",
      sourceDir,
      preparedDir,
      imageId: "im-other456",
    });
    expect(rebuilt.runtime.image).toBe("im-other456");
  });
});
