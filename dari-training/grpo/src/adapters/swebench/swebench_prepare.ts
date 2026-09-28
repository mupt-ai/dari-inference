import { mkdir, readFile, rm, writeFile } from "node:fs/promises";
import { existsSync } from "node:fs";
import { isAbsolute, join, parse as parsePath, relative, resolve, sep } from "node:path";
import type { TaskBundleManifest } from "../../tasks/bundle.js";
import { requiredRowString } from "./swebench_rows.js";
import { cloneSwebenchRepo } from "./swebench_clone.js";
import type { SwebenchTaskRow } from "./swebench_rows.js";
import { buildOfficialSwebenchTestSpec } from "./swebench_harness.js";
import { OFFICIAL_SWEBENCH_INSTANCE_WORKDIR } from "./swebench_setup.js";

const BUNDLE_MARKER_FILE = ".dari-training-swebench-bundle";
const BUNDLE_MARKER_TEXT = "dari-training swebench bundle\n";

export interface PrepareOptions {
  row: SwebenchTaskRow;
  outDir: string;
  runtimeImage: string;
  workdirInSandbox: string;
}

export interface PreparedBundleResult {
  instanceId: string;
  outDir: string;
  repoDir: string;
  promptPath: string;
  verifyPath: string;
  manifestPath: string;
  oracleTaskPath: string;
  testTargets: string[];
  testCommandSource: "official_swebench_harness";
}

export async function prepareSwebenchTaskBundle(options: PrepareOptions): Promise<PreparedBundleResult> {
  const instanceId = requiredRowString(options.row, "instance_id");
  const baseCommit = requiredRowString(options.row, "base_commit");
  const outDir = resolve(options.outDir);
  const repoDir = join(outDir, "repo");
  const promptPath = join(outDir, "prompt.md");
  const verifyPath = join(outDir, "verify.sh");
  const manifestPath = join(outDir, "task-bundle.json");
  const oracleTaskPath = join(outDir, "oracle-task.json");
  if (options.workdirInSandbox !== OFFICIAL_SWEBENCH_INSTANCE_WORKDIR) {
    throw new Error(`Official SWE-bench verifier scripts expect runtime.workdir to be ${OFFICIAL_SWEBENCH_INSTANCE_WORKDIR}`);
  }
  const testSpec = await buildDefaultSwebenchTestCommand(options.row);
  assertSafeOutputDirectory(outDir);

  if (existsSync(outDir)) {
    await assertForceRemovableOutputDirectory(outDir);
    await rm(outDir, { recursive: true, force: true });
  }

  await mkdir(outDir, { recursive: true });
  await writeFile(join(outDir, BUNDLE_MARKER_FILE), BUNDLE_MARKER_TEXT, "utf8");
  await cloneSwebenchRepo(options.row, repoDir, baseCommit);

  await writeFile(promptPath, formatSwebenchPrompt(options.row.problem_statement), "utf8");
  await writeFile(verifyPath, testSpec.command, "utf8");
  await writeFile(oracleTaskPath, `${JSON.stringify(options.row, null, 2)}\n`, "utf8");

  const manifest = buildTaskBundleManifest({
    row: options.row,
    repoDir: "repo",
    promptFile: "prompt.md",
    verifyFile: "verify.sh",
    runtimeImage: options.runtimeImage,
    workdirInSandbox: options.workdirInSandbox,
  });
  await writeFile(manifestPath, `${JSON.stringify(manifest, null, 2)}\n`, "utf8");

  return {
    instanceId,
    outDir,
    repoDir,
    promptPath,
    verifyPath,
    manifestPath,
    oracleTaskPath,
    testTargets: testSpec.targets,
    testCommandSource: testSpec.source,
  };
}

export async function buildDefaultSwebenchTestCommand(row: SwebenchTaskRow): Promise<{
  command: string;
  targets: string[];
  source: "official_swebench_harness";
}> {
  const spec = await buildOfficialSwebenchTestSpec(row);
  return {
    command: spec.evalScript,
    targets: spec.testDirectives,
    source: "official_swebench_harness",
  };
}

function assertSafeOutputDirectory(outDir: string): void {
  const cwd = resolve(process.cwd());
  const pathFromOutDirToCwd = relative(outDir, cwd);
  const cwdIsInsideOutDir =
    pathFromOutDirToCwd === "" ||
    (pathFromOutDirToCwd !== ".." && !pathFromOutDirToCwd.startsWith(`..${sep}`) && !isAbsolute(pathFromOutDirToCwd));
  if (outDir === parsePath(outDir).root || cwdIsInsideOutDir) {
    throw new Error(`Refusing to use unsafe output directory: ${outDir}`);
  }
}

// Only a directory this module created (it carries the marker) is replaced.
export async function assertForceRemovableOutputDirectory(outDir: string): Promise<void> {
  let marker: string;
  try {
    marker = await readFile(join(outDir, BUNDLE_MARKER_FILE), "utf8");
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
    throw new Error(`Refusing to replace ${outDir}: missing ${BUNDLE_MARKER_FILE} marker`);
  }
  if (marker !== BUNDLE_MARKER_TEXT) {
    throw new Error(`Refusing to replace ${outDir}: invalid ${BUNDLE_MARKER_FILE} marker`);
  }
}

export function formatSwebenchPrompt(problemStatement: unknown): string {
  const problem = typeof problemStatement === "string" ? problemStatement : JSON.stringify(problemStatement ?? "", null, 2);
  return `You are running inside a checkout of a repository for a SWE-bench task.

You will be provided with an issue statement explaining a problem to resolve. Your goal is to make the minimal source-code change needed to fix the issue and leave the repository with the correct patch in \`git diff\`.

<issue>
${problem}
</issue>

Rules:
- Do not edit, add, or delete tests unless the issue explicitly requires changing non-test fixtures that are part of product behavior.
- Do not modify benchmark metadata, this prompt, or generated harness files.
- Prefer small, targeted source changes over broad refactors.
- Run relevant tests or a targeted reproduction if practical. If testing is blocked, explain what blocked it.
- Remove temporary files, debug scripts, build artifacts, and caches that are not part of the fix.
- Do not use or print secrets/tokens. Do not call external services except normal package/test tooling if the repository already requires it.
- Leave your changes unstaged. The harness will collect \`git diff --binary HEAD\` after you finish.
`;
}

function buildTaskBundleManifest(options: {
  row: SwebenchTaskRow;
  repoDir: string;
  promptFile: string;
  verifyFile: string;
  runtimeImage: string;
  workdirInSandbox: string;
}): TaskBundleManifest {
  return {
    schemaVersion: 1,
    id: requiredRowString(options.row, "instance_id"),
    repoDir: options.repoDir,
    promptFile: options.promptFile,
    verifyFile: options.verifyFile,
    runtime: {
      image: options.runtimeImage,
      workdir: options.workdirInSandbox,
    },
  };
}
