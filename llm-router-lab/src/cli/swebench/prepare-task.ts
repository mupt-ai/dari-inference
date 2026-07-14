import { mkdir, readFile, rm, writeFile } from "node:fs/promises";
import { isMainModule } from "../main-module.js";
import { existsSync } from "node:fs";
import { isAbsolute, join, parse as parsePath, relative, resolve, sep } from "node:path";
import { assertKnownFlags, booleanFlag, parseCli, requiredStringFlag, stringValueFlag, type Flags } from "../args.js";
import { DEFAULT_CONFIG, DEFAULT_DATASET, DEFAULT_SPLIT } from "../../adapters/swebench/defaults.js";
import type { TaskBundleManifest } from "../../tasks/bundle.js";
import { fetchTaskRowFromHf, readTaskRowFromFile, requiredRowString } from "../../adapters/swebench/swebench_rows.js";
import { cloneSwebenchRepo } from "../../adapters/swebench/swebench_clone.js";
import type { SwebenchTaskRow } from "../../adapters/swebench/swebench_rows.js";
import { buildOfficialSwebenchTestSpec } from "../../adapters/swebench/swebench_harness.js";
import { OFFICIAL_SWEBENCH_INSTANCE_WORKDIR, officialSwebenchDockerImageForInstanceId } from "../../adapters/swebench/swebench_setup.js";

export { fetchSwebenchRowsFromHf, fetchTaskRowsByInstanceIdFromHf, parseTaskRows } from "../../adapters/swebench/swebench_rows.js";
export { isRetryableGitPrepareFailure } from "../../adapters/swebench/swebench_clone.js";
export type { SwebenchTaskRow } from "../../adapters/swebench/swebench_rows.js";

export { DEFAULT_MODAL_APP, DEFAULT_MODAL_IMAGE } from "../../modal/defaults.js";
export { DEFAULT_WORKDIR } from "../../sandbox/defaults.js";
export { DEFAULT_CONFIG, DEFAULT_DATASET, DEFAULT_SPLIT } from "../../adapters/swebench/defaults.js";
const BUNDLE_MARKER_FILE = ".router-lab-swebench-bundle";
const BUNDLE_MARKER_TEXT = "llm-router-lab swebench bundle\n";
const PREPARE_SWEBENCH_TASK_FLAGS = [
  "config",
  "dataset",
  "force",
  "instance-id",
  "modal-image",
  "no-oracle-task",
  "no-setup",
  "out-dir",
  "setup-command",
  "runtime-image",
  "split",
  "task-file",
  "task-json",
  "workdir-in-sandbox",
] as const;

export interface PrepareOptions {
  row: SwebenchTaskRow;
  outDir: string;
  force: boolean;
  writeOracle: boolean;
  setupCommands: string[];
  noSetup: boolean;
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
  oracleTaskPath?: string | undefined;
  testTargets: string[];
  testCommandSource: "official_swebench_harness";
  setupCommands: string[];
}

async function main(): Promise<void> {
  const parsed = parseCli(["prepare-swebench-task", ...process.argv.slice(2)]);
  assertKnownFlags(parsed.flags, PREPARE_SWEBENCH_TASK_FLAGS, "prepare-swebench-task");
  const row = await loadTaskRow(parsed.flags);
  const instanceId = requiredRowString(row, "instance_id");
  const workdirInSandbox = stringValueFlag(parsed.flags, "workdir-in-sandbox") ?? OFFICIAL_SWEBENCH_INSTANCE_WORKDIR;
  const result = await prepareSwebenchTaskBundle({
    row,
    outDir: resolve(stringValueFlag(parsed.flags, "out-dir") ?? join("runs", "prepared", instanceId)),
    force: booleanFlag(parsed.flags, "force"),
    writeOracle: !booleanFlag(parsed.flags, "no-oracle-task"),
    setupCommands: repeatedValueFlag(parsed.flags, "setup-command"),
    noSetup: booleanFlag(parsed.flags, "no-setup"),
    runtimeImage: stringValueFlag(parsed.flags, "runtime-image") ?? stringValueFlag(parsed.flags, "modal-image") ?? officialSwebenchDockerImageForInstanceId(instanceId),
    workdirInSandbox,
  });

  console.log(
    JSON.stringify(
      {
        ...result,
        collectCommand: [
          "bun run collect:sandbox-task --",
          "--sandbox-provider",
          "modal",
          "--task-bundle",
          shellQuote(result.manifestPath),
          "--best-model",
          "fireworks/deepseek-v4-pro",
          "--models",
          "fireworks/deepseek-v4-pro",
          "--max-turns",
          "10",
          "--out-dir",
          shellQuote(join("runs", `sandbox-swebench-${result.instanceId}`)),
        ].join(" "),
      },
      null,
      2,
    ),
  );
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
  const setupCommands = validateSetupCommands(options.setupCommands, options.noSetup);
  if (options.workdirInSandbox !== OFFICIAL_SWEBENCH_INSTANCE_WORKDIR) {
    throw new Error(`Official SWE-bench verifier scripts expect runtime.workdir to be ${OFFICIAL_SWEBENCH_INSTANCE_WORKDIR}`);
  }
  const testSpec = await buildDefaultSwebenchTestCommand(options.row);
  assertSafeOutputDirectory(outDir);

  if (existsSync(outDir)) {
    if (!options.force) throw new Error(`Refusing to overwrite existing output directory: ${outDir} (use --force)`);
    await assertForceRemovableOutputDirectory(outDir);
    await rm(outDir, { recursive: true, force: true });
  }

  await mkdir(outDir, { recursive: true });
  await writeFile(join(outDir, BUNDLE_MARKER_FILE), BUNDLE_MARKER_TEXT, "utf8");
  await cloneSwebenchRepo(options.row, repoDir, baseCommit);

  await writeFile(promptPath, formatSwebenchPrompt(options.row.problem_statement), "utf8");
  await writeFile(verifyPath, testSpec.command, "utf8");
  if (options.writeOracle) await writeFile(oracleTaskPath, `${JSON.stringify(options.row, null, 2)}\n`, "utf8");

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
    ...(options.writeOracle ? { oracleTaskPath } : {}),
    testTargets: testSpec.targets,
    testCommandSource: testSpec.source,
    setupCommands,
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

async function assertForceRemovableOutputDirectory(outDir: string): Promise<void> {
  const markerPath = join(outDir, BUNDLE_MARKER_FILE);
  let marker: string;
  try {
    marker = await readFile(markerPath, "utf8");
  } catch {
    throw new Error(`Refusing to --force remove ${outDir}: missing ${BUNDLE_MARKER_FILE} marker`);
  }
  if (marker !== BUNDLE_MARKER_TEXT) {
    throw new Error(`Refusing to --force remove ${outDir}: invalid ${BUNDLE_MARKER_FILE} marker`);
  }
}

async function loadTaskRow(flags: Flags): Promise<SwebenchTaskRow> {
  const taskFile = stringValueFlag(flags, "task-json") ?? stringValueFlag(flags, "task-file");
  const instanceId = stringValueFlag(flags, "instance-id");
  if (taskFile) return readTaskRowFromFile(taskFile, instanceId);
  return fetchTaskRowFromHf({
    dataset: stringValueFlag(flags, "dataset") ?? DEFAULT_DATASET,
    config: stringValueFlag(flags, "config") ?? DEFAULT_CONFIG,
    split: stringValueFlag(flags, "split") ?? DEFAULT_SPLIT,
    instanceId: requiredStringFlag(flags, "instance-id"),
  });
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

export function validateSetupCommands(setupCommands: string[], _noSetup: boolean): string[] {
  if (setupCommands.length > 0) {
    throw new Error("Task bundles do not include setup commands; bake setup into the runtime image instead");
  }
  return [];
}

function shellQuote(value: string): string {
  return `'${value.replaceAll("'", `'"'"'`)}'`;
}

function repeatedValueFlag(flags: Flags, name: string): string[] {
  const value = flags[name];
  if (value === undefined) return [];
  const values = Array.isArray(value) ? value : [value];
  if (values.some((entry) => typeof entry !== "string" || entry.length === 0)) throw new Error(`--${name} requires a value`);
  return values as string[];
}

if (isMainModule(import.meta.url)) {
  main().catch((error) => {
    console.error(error instanceof Error ? error.stack || error.message : String(error));
    process.exit(1);
  });
}
