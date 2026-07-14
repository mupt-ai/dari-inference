import { existsSync } from "node:fs";
import { mkdir, readdir, rm, writeFile } from "node:fs/promises";
import { dirname, join, posix, relative } from "node:path";
import { gzipSync } from "node:zlib";
import { writeJson } from "../storage/jsonl.js";
import type { ModelRef } from "../types.js";
import type { SandboxDecisionRecord, SandboxModelCallStatus, SandboxTrajectoryRecord, SandboxTurnRecord } from "./types.js";
import type { RunTrajectoryResult, TreeSearchArtifactPaths } from "./trajectoryTypes.js";

export const RESULT_MANIFEST_FILE = "manifest.json";
export const RESULT_PATHS_FILE = "paths.jsonl";
export const RESULT_TURNS_FILE = "turns.jsonl";
export const RESULT_DECISIONS_FILE = "decisions.jsonl";
export const RESULT_CONTEXTS_DIR = "contexts";
export const RESULT_DEBUG_DIR = "debug";
export const RESULT_DEBUG_PATHS_DIR = "paths";
export const RESULT_BASE_SNAPSHOT_FILE = "base-snapshot.json";
export const RESULT_SETUP_EVENTS_FILE = "setup-events.jsonl";

export { BASE_SNAPSHOT_PROGRESS_FILE } from "../sandbox/defaults.js";
export { DEFAULT_ARTIFACT_PREFIX } from "./defaults.js";

export interface TreeSearchArtifacts extends TreeSearchArtifactPaths {
  outDir: string;
  contextsDir: string;
  debugDir: string;
  baseSnapshotProgressPath: string;
  runPath: string;
  rootPath: string;
  decisionsPath: string;
}

export async function initializeTreeSearchArtifacts(options: {
  outDir: string;
  preserveExisting?: boolean | undefined;
}): Promise<TreeSearchArtifacts> {
  await mkdir(options.outDir, { recursive: true });
  const debugDir = join(options.outDir, RESULT_DEBUG_DIR);
  const artifactsRoot = join(debugDir, RESULT_DEBUG_PATHS_DIR);
  await mkdir(artifactsRoot, { recursive: true });
  const contextsDir = join(options.outDir, RESULT_CONTEXTS_DIR);
  await mkdir(contextsDir, { recursive: true });

  const artifacts: TreeSearchArtifacts = {
    outDir: options.outDir,
    contextsDir,
    debugDir,
    turnsPath: join(options.outDir, RESULT_TURNS_FILE),
    trajectoriesPath: join(options.outDir, RESULT_PATHS_FILE),
    baseSnapshotProgressPath: join(debugDir, RESULT_SETUP_EVENTS_FILE),
    artifactsRoot,
    runPath: join(options.outDir, RESULT_MANIFEST_FILE),
    rootPath: join(debugDir, RESULT_BASE_SNAPSHOT_FILE),
    decisionsPath: join(options.outDir, RESULT_DECISIONS_FILE),
  };

  if (!options.preserveExisting || !existsSync(artifacts.baseSnapshotProgressPath)) await writeFile(artifacts.baseSnapshotProgressPath, "", "utf8");
  return artifacts;
}

export async function resetBaseSnapshotProgressFile(artifacts: Pick<TreeSearchArtifacts, "baseSnapshotProgressPath">): Promise<void> {
  await writeFile(artifacts.baseSnapshotProgressPath, "", "utf8");
}

export async function resetTrajectoryOutputFiles(
  artifacts: Pick<TreeSearchArtifacts, "turnsPath" | "trajectoriesPath" | "contextsDir" | "decisionsPath">,
): Promise<void> {
  await Promise.all([
    writeFile(artifacts.turnsPath, "", "utf8"),
    writeFile(artifacts.trajectoriesPath, "", "utf8"),
    rm(artifacts.decisionsPath, { force: true }),
    rm(artifacts.contextsDir, { recursive: true, force: true }).then(() => mkdir(artifacts.contextsDir, { recursive: true })),
  ]);
}

export async function writeTrajectoryArtifacts(artifacts: TreeSearchArtifacts, results: RunTrajectoryResult[]): Promise<void> {
  const steps = results.flatMap((result) => result.steps);
  await Promise.all([
    writeJsonlFile(
      artifacts.turnsPath,
      steps.map((step) => publicTurnRecord(step.turn)),
    ),
    writeJsonlFile(
      artifacts.trajectoriesPath,
      results.map((result) => publicPathRecord(result.record)),
    ),
  ]);
  await writeRawContextArtifacts(artifacts, steps);
}

export async function writeDecisionArtifacts(
  artifacts: Pick<TreeSearchArtifacts, "decisionsPath">,
  decisions: SandboxDecisionRecord[],
): Promise<void> {
  await writeJsonlFile(artifacts.decisionsPath, decisions);
}

export async function writeJsonlFile<T>(path: string, rows: T[]): Promise<void> {
  await writeFile(path, rows.map((row) => JSON.stringify(row)).join("\n") + (rows.length === 0 ? "" : "\n"), "utf8");
}

export async function writeRootSnapshotArtifact(
  artifacts: Pick<TreeSearchArtifacts, "rootPath">,
  value: unknown,
): Promise<void> {
  await writeJson(artifacts.rootPath, value);
}

export async function writeRunArtifact(artifacts: Pick<TreeSearchArtifacts, "runPath">, value: unknown): Promise<void> {
  await writeJson(artifacts.runPath, value);
}

function publicPathRecord(record: SandboxTrajectoryRecord): Record<string, unknown> {
  const test = testRecord(record.testsPassed, record.testExitCode);
  return compactObject({
    pathId: record.trajectoryId,
    pathType: pathType(record.policy),
    rolloutPolicy: pathType(record.policy) === "substitution" ? "suffix_owner" : undefined,
    status: record.status,
    startSnapshot: record.startSnapshotId,
    finalSnapshot: record.finalSnapshotId,
    turns: record.turns,
    modelAttempts: record.modelCalls,
    branchFromTurn: record.substitutionTurnIndex === undefined ? undefined : record.substitutionTurnIndex + 1,
    branchModel: record.substitutionModel,
    test,
    durationMs: record.durationMs,
  });
}

function publicTurnRecord(turn: SandboxTurnRecord): Record<string, unknown> {
  const contextPath = relativeContextPath(turn.trajectoryId, turn.turnIndex + 1);
  return compactObject({
    pathId: turn.trajectoryId,
    turn: turn.turnIndex + 1,
    contextPath,
    contextArtifactPath: contextPath,
    parentSnapshot: turn.parentSnapshotId,
    snapshot: turn.snapshotId,
    model: turn.model,
    terminal: turn.terminal,
    stop: turn.stopReason,
    toolCalls: turn.toolCallCount,
    toolErrors: turn.toolErrorCount,
    usage: turn.usage,
    modelCall: publicModelCallStatus(turn.modelCallStatus),
    durationMs: turn.durationMs,
  });
}

async function writeRawContextArtifacts(
  artifacts: Pick<TreeSearchArtifacts, "outDir">,
  steps: Array<RunTrajectoryResult["steps"][number]>,
): Promise<void> {
  const referencedContextPaths = new Set(steps.map((step) => relativeContextPath(step.turn.trajectoryId, step.turn.turnIndex + 1)));
  await Promise.all(
    steps.map(async (step) => {
      const contextPath = relativeContextPath(step.turn.trajectoryId, step.turn.turnIndex + 1);
      const outputPath = join(artifacts.outDir, contextPath);
      await mkdir(dirname(outputPath), { recursive: true });
      await writeFile(outputPath, gzipSync(Buffer.from(`${JSON.stringify(rawContextArtifact(step), null, 2)}\n`, "utf8"), { level: 9 }));
    }),
  );
  await pruneUnreferencedContextArtifacts(join(artifacts.outDir, RESULT_CONTEXTS_DIR), referencedContextPaths);
}

async function pruneUnreferencedContextArtifacts(contextsDir: string, referencedContextPaths: ReadonlySet<string>): Promise<void> {
  if (!existsSync(contextsDir)) return;
  await pruneContextDir(contextsDir, contextsDir, referencedContextPaths);
}

async function pruneContextDir(rootDir: string, dir: string, referencedContextPaths: ReadonlySet<string>): Promise<void> {
  for (const entry of await readdir(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) {
      await pruneContextDir(rootDir, path, referencedContextPaths);
      if ((await readdir(path)).length === 0) await rm(path, { recursive: true, force: true });
      continue;
    }
    const relativePath = posix.join(RESULT_CONTEXTS_DIR, relative(rootDir, path).replaceAll("\\", "/"));
    if (!referencedContextPaths.has(relativePath)) await rm(path, { force: true });
  }
}

function rawContextArtifact(step: RunTrajectoryResult["steps"][number]): Record<string, unknown> {
  const turn = step.turn;
  return {
    schemaVersion: 1,
    kind: "sandbox_turn_raw_context",
    runId: turn.runId,
    task: turn.task,
    taskId: turn.task.taskId,
    instanceId: turn.task.taskId,
    pathId: turn.trajectoryId,
    trajectoryId: turn.trajectoryId,
    policy: turn.policy,
    turn: turn.turnIndex + 1,
    turnIndex: turn.turnIndex,
    depth: turn.depth,
    parentSnapshot: turn.parentSnapshotId,
    snapshot: turn.snapshotId,
    model: turn.model,
    candidateModel: turn.model,
    branchFromTurn: turn.substitutionTurnIndex === undefined ? null : turn.substitutionTurnIndex + 1,
    branchModel: turn.substitutionModel ?? null,
    systemPrompt: step.input.systemPrompt,
    availableTools: step.input.availableTools,
    tools: step.input.availableTools,
    messages: step.input.messages,
    assistantMessage: step.assistantMessage,
    usage: turn.usage ?? null,
    stop: turn.stopReason ?? null,
    modelCall: publicModelCallStatus(turn.modelCallStatus) ?? null,
    toolCallSummary: {
      toolCalls: turn.toolCallCount,
      toolErrors: turn.toolErrorCount,
    },
    terminal: turn.terminal,
    durationMs: turn.durationMs,
    sourceArtifacts: {
      eventsPath: relativeTurnDebugArtifactPath(turn.trajectoryId, turn.turnIndex + 1, "events.jsonl"),
      tracePath: relativeTurnDebugArtifactPath(turn.trajectoryId, turn.turnIndex + 1, "trace.json"),
    },
  };
}

function pathType(policy: SandboxTrajectoryRecord["policy"]): "baseline" | "substitution" {
  return policy === "baseline" ? "baseline" : "substitution";
}

function testRecord(passed: boolean | undefined, exitCode: number | null | undefined): { passed?: boolean; exitCode?: number | null } | undefined {
  if (passed === undefined && exitCode === undefined) return undefined;
  return compactObject({ passed, exitCode }) as { passed?: boolean; exitCode?: number | null };
}

function publicModelCallStatus(status: SandboxModelCallStatus | undefined): Record<string, unknown> | undefined {
  if (status === undefined) return undefined;
  return compactObject({
    status: status.status,
    attempts: status.attempts,
    maxAttempts: status.maxAttempts,
    message: status.message,
  });
}

function compactObject<T extends Record<string, unknown>>(value: T): T {
  for (const key of Object.keys(value)) {
    if (value[key] === undefined) delete value[key];
  }
  return value;
}

export function relativePathDebugDir(pathId: string, turn: number): string {
  return join(RESULT_DEBUG_DIR, RESULT_DEBUG_PATHS_DIR, pathId, `turn-${String(turn).padStart(3, "0")}`);
}

export function relativeContextPath(pathId: string, turn: number): string {
  return posix.join(RESULT_CONTEXTS_DIR, safePathSegment(pathId), `turn-${String(turn).padStart(3, "0")}.json.gz`);
}

function relativeTurnDebugArtifactPath(pathId: string, turn: number, file: string): string {
  return posix.join(RESULT_DEBUG_DIR, RESULT_DEBUG_PATHS_DIR, pathId, `turn-${String(turn).padStart(3, "0")}`, file);
}

export function compactModelName(model: ModelRef): string {
  const modelName = model.model.split("/").filter(Boolean).at(-1) ?? model.model;
  const parts = [model.provider, modelName];
  if (model.thinkingLevel !== undefined) parts.push(model.thinkingLevel);
  return parts.map(safePathSegment).join("--");
}

function safePathSegment(value: string): string {
  const segment = value.replace(/[^a-zA-Z0-9_.-]+/g, "_");
  return segment.length === 0 || segment === "." || segment === ".." ? "_" : segment;
}
