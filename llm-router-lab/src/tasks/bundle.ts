import { readFile, realpath } from "node:fs/promises";
import { dirname, isAbsolute, relative, resolve } from "node:path";
import type { SandboxTestFile } from "../sandbox/types.js";
import type { TaskRef } from "../types.js";

export const TASK_BUNDLE_VERIFY_REMOTE_PATH = "/eval.sh";
export const TASK_BUNDLE_TEST_COMMAND = `/bin/bash ${TASK_BUNDLE_VERIFY_REMOTE_PATH}`;

export interface TaskBundleRuntime {
  image: string;
  workdir: string;
}

export interface TaskBundleManifest {
  schemaVersion?: 1 | undefined;
  id: string;
  repoDir: string;
  promptFile: string;
  verifyFile: string;
  runtime: TaskBundleRuntime;
}

export interface ResolvedTaskBundle {
  manifestPath: string;
  rootDir: string;
  manifest: TaskBundleManifest;
  id: string;
  task: TaskRef;
  repoDir: string;
  promptFile: string;
  prompt: string;
  verifyFile: string;
  verifyScript: string;
  runtime: TaskBundleRuntime;
  testCommand: string;
  testFiles: SandboxTestFile[];
}

export interface LoadTaskBundleOptions {
  /**
   * Skip the repo checkout existence requirement. Fork/replay flows never
   * upload the repo (they restore recorded snapshots), and adapters may prune
   * the checkout after the baseline completes.
   */
  requireRepo?: boolean | undefined;
}

export async function loadTaskBundle(manifestPath: string, options: LoadTaskBundleOptions = {}): Promise<ResolvedTaskBundle> {
  const requireRepo = options.requireRepo ?? true;
  const absoluteManifestPath = resolve(manifestPath);
  const rootDir = dirname(absoluteManifestPath);
  const realRootDir = await realpath(rootDir);
  const manifest = parseTaskBundleManifest(await readFile(absoluteManifestPath, "utf8"));
  const resolvedRepoDir = resolveBundlePath(rootDir, manifest.repoDir, "repoDir");
  const resolvedPromptFile = resolveBundlePath(rootDir, manifest.promptFile, "promptFile");
  const resolvedVerifyFile = resolveBundlePath(rootDir, manifest.verifyFile, "verifyFile");
  assertInsideBundle(rootDir, resolvedRepoDir, "repoDir");
  assertInsideBundle(rootDir, resolvedPromptFile, "promptFile");
  assertInsideBundle(rootDir, resolvedVerifyFile, "verifyFile");
  const repoDir = requireRepo ? await realpath(resolvedRepoDir) : resolvedRepoDir;
  const promptFile = await realpath(resolvedPromptFile);
  const verifyFile = await realpath(resolvedVerifyFile);
  const realManifestPath = await realpath(absoluteManifestPath);
  assertInsideBundle(realRootDir, repoDir, "repoDir");
  assertInsideBundle(realRootDir, promptFile, "promptFile");
  assertInsideBundle(realRootDir, verifyFile, "verifyFile");
  assertOutsideRepo(resolvedRepoDir, absoluteManifestPath, "task bundle manifest");
  assertOutsideRepo(resolvedRepoDir, resolvedPromptFile, "promptFile");
  assertOutsideRepo(resolvedRepoDir, resolvedVerifyFile, "verifyFile");
  assertOutsideRepo(repoDir, realManifestPath, "task bundle manifest");
  assertOutsideRepo(repoDir, promptFile, "promptFile");
  assertOutsideRepo(repoDir, verifyFile, "verifyFile");

  const verifyScript = await readFile(verifyFile, "utf8");
  return {
    manifestPath: realManifestPath,
    rootDir,
    manifest,
    id: manifest.id,
    task: { environment: "task_bundle", taskId: manifest.id },
    repoDir,
    promptFile,
    prompt: await readFile(promptFile, "utf8"),
    verifyFile,
    verifyScript,
    runtime: manifest.runtime,
    testCommand: TASK_BUNDLE_TEST_COMMAND,
    testFiles: [{ path: TASK_BUNDLE_VERIFY_REMOTE_PATH, content: verifyScript }],
  };
}

export function parseTaskBundleManifest(text: string): TaskBundleManifest {
  let raw: unknown;
  try {
    raw = JSON.parse(text);
  } catch (error) {
    throw new Error(`Task bundle manifest must be valid JSON: ${error instanceof Error ? error.message : String(error)}`);
  }
  if (!isRecord(raw)) throw new Error("Task bundle manifest must be a JSON object");

  rejectUnsupportedKeys(raw, ["schemaVersion", "id", "repoDir", "promptFile", "verifyFile", "runtime"], "Task bundle manifest");
  if (raw.schemaVersion !== undefined && raw.schemaVersion !== 1) throw new Error("Task bundle schemaVersion must be 1");

  return {
    ...(raw.schemaVersion === undefined ? {} : { schemaVersion: 1 as const }),
    id: requiredString(raw, "id"),
    repoDir: requiredString(raw, "repoDir"),
    promptFile: requiredString(raw, "promptFile"),
    verifyFile: requiredString(raw, "verifyFile"),
    runtime: parseRuntime(raw.runtime),
  };
}

function parseRuntime(value: unknown): TaskBundleRuntime {
  if (!isRecord(value)) throw new Error("Task bundle runtime must be an object");
  rejectUnsupportedKeys(value, ["image", "workdir"], "Task bundle runtime");
  const image = requiredString(value, "image", "runtime.image");
  const workdir = requiredString(value, "workdir", "runtime.workdir");
  if (!workdir.startsWith("/")) throw new Error("Task bundle runtime.workdir must be an absolute sandbox path");
  return { image, workdir };
}

function resolveBundlePath(rootDir: string, value: string, label: string): string {
  if (isAbsolute(value)) throw new Error(`Task bundle ${label} must be relative to the manifest`);
  return resolve(rootDir, value);
}

function assertOutsideRepo(repoDir: string, targetPath: string, label: string): void {
  const relativePath = relative(repoDir, targetPath);
  const isInsideRepo = relativePath === "" || (!relativePath.startsWith("..") && !isAbsolute(relativePath));
  if (isInsideRepo) {
    throw new Error(`Task bundle ${label} must be outside repoDir so judge-only files are not uploaded to the sandbox`);
  }
}

function assertInsideBundle(rootDir: string, targetPath: string, label: string): void {
  const relativePath = relative(rootDir, targetPath);
  const isInside = relativePath === "" || (!relativePath.startsWith("..") && !isAbsolute(relativePath));
  if (!isInside) throw new Error(`Task bundle ${label} must resolve inside the bundle directory`);
}

function rejectUnsupportedKeys(record: Record<string, unknown>, allowed: string[], label: string): void {
  const allowedKeys = new Set(allowed);
  const unsupported = Object.keys(record).filter((key) => !allowedKeys.has(key));
  if (unsupported.length > 0) throw new Error(`${label} contains unsupported field(s): ${unsupported.join(", ")}`);
}

function requiredString(record: Record<string, unknown>, name: string, label = name): string {
  const value = record[name];
  if (typeof value !== "string" || value.length === 0) throw new Error(`Task bundle ${label} must be a non-empty string`);
  return value;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}
