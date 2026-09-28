import { mkdtemp, mkdir, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import type { SandboxTestResult } from "../../agent/types.js";
import { runCommand } from "../../utils/process.js";
import { harborRow, isHarborRow } from "./harbor_rows.js";
import { harborTestGrader, prepareHarborTaskBundle } from "./harbor_prepare.js";
import { HARBOR_TASK_FILES } from "./harbor_hub.js";
import { localHarborRows } from "./harbor_tasks.js";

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

describe("localHarborRows", () => {
  let dir: string;
  let outDir: string;

  beforeEach(async () => {
    dir = await mkdtemp(join(tmpdir(), "harbor-local-"));
    outDir = await mkdtemp(join(tmpdir(), "harbor-run-"));
    for (const task of ["task-b", "task-a"]) {
      for (const file of HARBOR_TASK_FILES) {
        await mkdir(dirname(join(dir, task, file)), { recursive: true });
        await writeFile(join(dir, task, file), `${task}:${file}`);
      }
      await mkdir(join(dir, task, "solution"));
      await writeFile(join(dir, task, "solution", "solve.sh"), "answer");
    }
    await mkdir(join(dir, ".cache"));
  });

  afterEach(async () => {
    await rm(dir, { recursive: true, force: true });
    await rm(outDir, { recursive: true, force: true });
  });

  it("copies every task, or the named ones, into the run without solutions", async () => {
    expect((await localHarborRows(dir, undefined, outDir)).map((row) => row.instance_id)).toEqual([
      "task-a",
      "task-b",
    ]);
    expect(await localHarborRows(dir, ["task-b"], outDir)).toEqual([
      { instance_id: "task-b", _task_source: "harbor", _harbor_local: true },
    ]);
    const source = join(outDir, "harbor", "task-a", "source");
    await expect(readFile(join(source, "instruction.md"), "utf8")).resolves.toBe(
      "task-a:instruction.md",
    );
    await expect(readFile(join(source, "solution", "solve.sh"))).rejects.toThrow();
    await expect(localHarborRows(dir, ["missing"], outDir)).rejects.toThrow(
      "no task directories missing",
    );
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
