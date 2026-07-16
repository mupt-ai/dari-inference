#!/usr/bin/env node

import { access, mkdir, readFile } from "node:fs/promises";
import { basename, join, resolve } from "node:path";

import {
  DEFAULT_CONFIG,
  DEFAULT_DATASET,
  DEFAULT_SPLIT,
  DEFAULT_SWEBENCH_MAX_TURNS,
  DEFAULT_SWEBENCH_MODEL_TIMEOUT_MS,
  DEFAULT_SWEBENCH_SNAPSHOT_TTL_MS,
  DEFAULT_SWEBENCH_TEST_TIMEOUT_MS,
  DEFAULT_SWEBENCH_TOOL_TIMEOUT_MS,
} from "../../adapters/swebench/defaults.js";
import { OFFICIAL_SWEBENCH_INSTANCE_WORKDIR } from "../../adapters/swebench/swebench_setup.js";
import {
  parseTaskRows,
  requiredRowString,
  type SwebenchTaskRow,
} from "../../adapters/swebench/swebench_rows.js";
import {
  createEvalCatalogSnapshot,
  createEvalPermutation,
  type GrpoEvalCatalogSnapshot,
  type GrpoEvalPermutation,
} from "../../orchestration/evalPermutation.js";
import { runGrpoTaskGroup, type GrpoGroupResult } from "../../orchestration/groupRunner.js";
import { GrpoPolicyClient, type GrpoPolicyHealth } from "../../orchestration/policyClient.js";
import { ModalSandboxManager } from "../../modal/ModalSandboxManager.js";
import { DEFAULT_MODAL_APP } from "../../modal/defaults.js";
import type { ModalSandboxConfig } from "../../modal/types.js";
import {
  loadProductionRoutingExperiment,
  type ProductionRouterIdentity,
  type ProductionRoutingExperiment,
} from "../../routing/productionRouting.js";
import {
  DEFAULT_BASE_SNAPSHOT_HEARTBEAT_INTERVAL_MS,
  DEFAULT_BASE_SNAPSHOT_STALE_WARNING_MS,
  DEFAULT_SANDBOX_OPERATION_TIMEOUT_MS,
  DEFAULT_SANDBOX_SESSION_TIMEOUT_MS,
  DEFAULT_UPLOAD_EXCLUDES,
} from "../../sandbox/defaults.js";
import { resolveUploadExcludes } from "../../sandbox/uploadExcludes.js";
import { appendJsonl, writeTextAtomically } from "../../storage/jsonl.js";
import { defaultRunId } from "../../utils/ids.js";
import { nowIso } from "../../utils/time.js";
import { formatErrorForLog, ProgressLogger } from "../../utils/progressLogger.js";
import {
  assertKnownFlags,
  booleanFlag,
  numberFlag,
  parseCli,
  requiredStringFlag,
  stringFlag,
  stringListFlag,
  stringValueFlag,
  type Flags,
} from "../args.js";
import { isMainModule } from "../main-module.js";
import { rowSelectionForFlags, swebenchSnapshotCachePath } from "./flags.js";
import { loadRows } from "./rows.js";
import { prepareSwebenchTask } from "./task-runner.js";

const OFFICIAL_SWEBENCH_PER_TASK_IMAGE = "official-swebench-image-per-task";
const SWEBENCH_UPLOAD_EXCLUDES = [".git", "*/.git"];
const DEFAULT_TASK_COUNT = 10;
const DEFAULT_TRAJECTORY_COUNT = 6;
const DEFAULT_BUDGET_USD = 200;
const DEFAULT_SEED = 42;
const DEFAULT_POLICY_TIMEOUT_MS = 60 * 60 * 1_000;

const FLAGS = [
  "router-id",
  "organization-id",
  "api-key-env",
  "policy-endpoint",
  "policy-token-env",
  "policy-timeout-ms",
  "run-id",
  "out-dir",
  "instance-id",
  "instances-file",
  "rows-file",
  "row-file-template",
  "offset",
  "limit",
  "tasks",
  "trajectories",
  "trajectory-concurrency",
  "max-turns",
  "budget-usd",
  "seed",
  "evaluation",
  "continue-grpo-checkpoint",
  "preference-bonus-weight",
  "preferred-models",
  "router-history-char-budget",
  "no-progress",
  "verbose",
] as const;

export interface RunGrpoOptions {
  mode: "train" | "evaluation";
  continueGrpoCheckpoint: boolean;
  routerId: string;
  identity: ProductionRouterIdentity;
  identityKind: "api_key" | "organization_id";
  policyEndpoint: string;
  policyBearerToken: string | undefined;
  policyTimeoutMs: number;
  runId: string;
  outDir: string;
  taskCount: number;
  trajectoryCount: number;
  trajectoryConcurrency: number;
  maxTurns: number;
  budgetUsd: number;
  seed: number;
  preferenceBonusWeight: number;
  preferredModels: string[];
  routerHistoryCharBudget: number | undefined;
  verbose: boolean;
}

interface GrpoRunManifest {
  schemaVersion: 1;
  kind: "swebench_grpo_run";
  mode?: "train" | "evaluation";
  continueGrpoCheckpoint?: boolean;
  runId: string;
  routerId: string;
  sourceRoutingStrategy: string | null;
  experimentRoutingStrategy: "slm";
  identityKind: "api_key" | "organization_id";
  policyEndpoint: string;
  taskCount: number;
  trajectoryCount: number;
  trajectoryConcurrency: number;
  maxTurns: number;
  budgetUsd: number;
  budgetScope: "model_provider_cost";
  seed: number;
  preferenceBonusWeight?: number;
  preferredModels?: string[];
  routerHistoryCharBudget?: number | null;
  dataset: string;
  config: string;
  split: string;
  policyAtLaunch: GrpoPolicyHealth;
  createdAt: string;
}

interface GrpoRunSummary {
  schemaVersion: 1;
  kind: "swebench_grpo_run_summary";
  mode: "train" | "evaluation";
  runId: string;
  status: "running" | "completed" | "budget_exhausted" | "failed";
  completedTaskCount: number;
  selectedTaskCount: number;
  totalProviderCostUsd: number;
  budgetUsd: number;
  budgetScope: "model_provider_cost";
  lastPolicyVersion: number;
  groups: GrpoGroupResult[];
  error?: string | undefined;
  updatedAt: string;
}

export async function main(argv: string[]): Promise<void> {
  const { flags } = parseCli(["run-swebench-grpo", ...argv]);
  assertKnownFlags(flags, FLAGS, "run:swebench-grpo");
  const options = resolveOptions(flags);
  const logger = new ProgressLogger({
    title: "SWE-bench GRPO",
    stream: process.stderr,
    enabled: !booleanFlag(flags, "no-progress"),
    verbose: options.verbose,
  });
  const statusPath = join(options.outDir, "status.jsonl");
  let groups: GrpoGroupResult[] = [];
  try {
    await mkdir(options.outDir, { recursive: true });
    const policyClient = new GrpoPolicyClient(options.policyEndpoint, {
      timeoutMs: options.policyTimeoutMs,
      ...(options.policyBearerToken === undefined
        ? {}
        : { bearerToken: options.policyBearerToken }),
    });
    const experiment = await loadProductionRoutingExperiment({
      routerId: options.routerId,
      ...options.identity,
    });
    const state = await loadOrCreateRunState(options, flags, experiment, policyClient);
    await assertPolicyContinuity(options, state.rows, state.policyAtLaunch, policyClient);
    const uploadExcludes = resolveUploadExcludes([
      ...DEFAULT_UPLOAD_EXCLUDES,
      ...SWEBENCH_UPLOAD_EXCLUDES,
    ]);
    logger.update({ taskTotal: state.rows.length, completed: 0, failed: 0, skipped: 0 });

    for (const [index, row] of state.rows.entries()) {
      const instanceId = requiredRowString(row, "instance_id");
      const groupId = `${options.runId}-task-${String(index + 1).padStart(3, "0")}`;
      const groupOutDir = join(options.outDir, "tasks", instanceId, "grpo");
      const existing = await readGroupResult(groupOutDir);
      if (options.mode === "evaluation" && existing === undefined) {
        await assertEvaluationPolicyVersion(policyClient, state.policyAtLaunch.policyVersion);
      }
      if (existing === undefined && shouldStopBeforeNextGroup(groups, options.budgetUsd)) {
        const summary = runSummary(options, state.rows.length, groups, "budget_exhausted");
        await writeSummary(options.outDir, summary);
        await appendJsonl(statusPath, {
          event: "budget_guard_stopped_before_group",
          taskId: instanceId,
          index,
          spentUsd: summary.totalProviderCostUsd,
          budgetUsd: options.budgetUsd,
          projectedNextGroupUsd: maximumObservedGroupCost(groups),
          createdAt: nowIso(),
        });
        process.stdout.write(`${JSON.stringify(summary, null, 2)}\n`);
        return;
      }

      logger.update({
        taskIndex: index,
        currentTask: instanceId,
        phase: "preparing task",
        lastEvent: `preparing ${instanceId}`,
      });
      await appendJsonl(statusPath, {
        event: existing === undefined ? "group_started" : "group_resuming",
        groupId,
        taskId: instanceId,
        index,
        createdAt: nowIso(),
      });
      const prepared = await prepareTask({
        row,
        index,
        outDir: options.outDir,
        uploadExcludes,
        logger,
        statusPath,
      });
      const manager = new ModalSandboxManager(prepared.modal, {
        operationTimeoutMs: DEFAULT_SANDBOX_OPERATION_TIMEOUT_MS,
      });
      let group: GrpoGroupResult;
      try {
        const groupOptions: Parameters<typeof runGrpoTaskGroup>[0] = {
          groupId,
          outDir: groupOutDir,
          manager,
          experiment,
          evalPermutation: state.evalPermutations[index] as GrpoEvalPermutation,
          policyClient,
          trajectoryCount: options.trajectoryCount,
          trajectoryConcurrency: options.trajectoryConcurrency,
          updatePolicy: options.mode === "train",
          preferenceBonusWeight: options.preferenceBonusWeight,
          preferredModels: options.preferredModels,
          ...(options.routerHistoryCharBudget === undefined
            ? {}
            : { routerHistoryCharBudget: options.routerHistoryCharBudget }),
          run: {
            task: prepared.bundle.task,
            message: prepared.bundle.prompt,
            workingDir: prepared.bundle.repoDir,
            outDir: groupOutDir,
            sandbox: prepared.modal,
            setupCommands: prepared.setupCommands,
            uploadExcludes,
            testCommand: prepared.bundle.testCommand,
            testFiles: prepared.bundle.testFiles,
            maxTurns: options.maxTurns,
            modelTimeoutMs: DEFAULT_SWEBENCH_MODEL_TIMEOUT_MS,
            toolTimeoutMs: DEFAULT_SWEBENCH_TOOL_TIMEOUT_MS,
            testTimeoutMs: DEFAULT_SWEBENCH_TEST_TIMEOUT_MS,
            sandboxOperationTimeoutMs: DEFAULT_SANDBOX_OPERATION_TIMEOUT_MS,
            setupHeartbeatIntervalMs: DEFAULT_BASE_SNAPSHOT_HEARTBEAT_INTERVAL_MS,
            setupStaleWarningMs: DEFAULT_BASE_SNAPSHOT_STALE_WARNING_MS,
            runId: groupId,
            rootSnapshotCache: prepared.rootSnapshotCache,
            resumeFromExisting: true,
            gradeTest: prepared.gradeTest,
            onProgress: async (event) => {
              logger.update({
                phase: event.phase,
                lastEvent: event.message,
                currentTask: instanceId,
              });
            },
          },
        };
        let completedTurns = await groupCompletedTurns(
          groupOutDir,
          options.trajectoryCount,
        );
        const continuationLimit = options.maxTurns * options.trajectoryCount;
        for (let continuationAttempt = 0; ; continuationAttempt += 1) {
          try {
            group = await runGrpoTaskGroup(groupOptions);
            break;
          } catch (error) {
            if (
              !isIncompleteTrajectoryError(error) ||
              continuationAttempt >= continuationLimit
            ) {
              throw error;
            }
            const nextCompletedTurns = await groupCompletedTurns(
              groupOutDir,
              options.trajectoryCount,
            );
            if (nextCompletedTurns <= completedTurns) throw error;
            completedTurns = nextCompletedTurns;
            await appendJsonl(statusPath, {
              event: "group_trajectory_continuing",
              groupId,
              taskId: instanceId,
              index,
              continuationAttempt: continuationAttempt + 1,
              completedTurns,
              reason: error.message,
              createdAt: nowIso(),
            });
            logger.update({
              phase: "continuing trajectory",
              lastEvent: `${instanceId}: continuing after incomplete model turn`,
            });
          }
        }
      } finally {
        await manager.close();
      }
      if (
        options.mode === "evaluation" &&
        (group.policyVersion !== state.policyAtLaunch.policyVersion ||
          group.nextPolicyVersion !== state.policyAtLaunch.policyVersion)
      ) {
        throw new Error(
          `GRPO evaluation expected fixed policy v${state.policyAtLaunch.policyVersion}, got v${group.policyVersion} -> v${group.nextPolicyVersion}`,
        );
      }
      groups.push(group);
      await appendJsonl(statusPath, {
        event: "group_completed",
        groupId,
        taskId: instanceId,
        index,
        costUsd: group.totalCostUsd,
        policyVersion: group.nextPolicyVersion,
        createdAt: nowIso(),
      });
      await writeSummary(options.outDir, runSummary(options, state.rows.length, groups, "running"));
      logger.update({
        completed: groups.length,
        phase: "group completed",
        lastEvent: `${instanceId}: $${group.totalCostUsd.toFixed(2)}, policy v${group.nextPolicyVersion}`,
      });
    }

    const summary = runSummary(options, state.rows.length, groups, "completed");
    await writeSummary(options.outDir, summary);
    await appendJsonl(statusPath, { event: "run_completed", ...summary, createdAt: nowIso() });
    process.stdout.write(`${JSON.stringify(summary, null, 2)}\n`);
  } catch (error) {
    const message = formatErrorForLog(error, { verbose: options.verbose });
    const summary = runSummary(options, options.taskCount, groups, "failed", message);
    await writeSummary(options.outDir, summary).catch(() => undefined);
    await appendJsonl(statusPath, { event: "run_failed", error: message, createdAt: nowIso() }).catch(
      () => undefined,
    );
    logger.error(message);
    process.exitCode = 1;
  } finally {
    logger.close();
  }
}

async function loadOrCreateRunState(
  options: RunGrpoOptions,
  flags: Flags,
  experiment: ProductionRoutingExperiment,
  policyClient: GrpoPolicyClient,
): Promise<{
  rows: SwebenchTaskRow[];
  evalSnapshot: GrpoEvalCatalogSnapshot;
  evalPermutations: GrpoEvalPermutation[];
  policyAtLaunch: GrpoPolicyHealth;
}> {
  const manifestPath = join(options.outDir, "run-manifest.json");
  const rowsPath = join(options.outDir, "selected-rows.json");
  const evalSnapshotPath = join(options.outDir, "public-eval-catalog.json");
  const evalGroupsPath = join(options.outDir, "eval-groups.jsonl");
  if (await pathExists(manifestPath)) {
    const manifest = await readJson<GrpoRunManifest>(manifestPath);
    assertResumeManifest(manifest, options);
    if (manifest.sourceRoutingStrategy !== experiment.sourceRoutingStrategy) {
      throw new Error(
        `Production source routing strategy changed from ${String(manifest.sourceRoutingStrategy)} to ${String(experiment.sourceRoutingStrategy)}`,
      );
    }
    const rows = await readJson<SwebenchTaskRow[]>(rowsPath);
    const evalSnapshot = await readJson<GrpoEvalCatalogSnapshot>(evalSnapshotPath);
    const evalPermutations = await readJsonl<GrpoEvalPermutation>(evalGroupsPath);
    if (rows.length !== options.taskCount || evalPermutations.length !== rows.length) {
      throw new Error("Frozen GRPO task/eval artifacts do not match the run manifest");
    }
    return { rows, evalSnapshot, evalPermutations, policyAtLaunch: manifest.policyAtLaunch };
  }

  const health = await policyClient.health();
  if (!health.healthy) {
    throw new Error(`GRPO policy server is unhealthy: ${health.error ?? "unknown error"}`);
  }
  if (
    options.mode === "train" &&
    !options.continueGrpoCheckpoint &&
    (health.initialization !== "base_model" ||
      health.policyVersion !== 0 ||
      health.appliedUpdateCount !== 0)
  ) {
    throw new Error(
      `New GRPO run requires a clean base-model policy server; got ${health.initialization}, policy v${health.policyVersion}, ${health.appliedUpdateCount} applied updates`,
    );
  }
  if (
    options.mode === "train" &&
    options.continueGrpoCheckpoint &&
    health.initialization !== "resumed_checkpoint"
  ) {
    throw new Error(
      `Continued GRPO training requires a durable GRPO checkpoint; got ${health.initialization}`,
    );
  }
  const rows = await selectedTaskRows(flags, options.taskCount);
  if (rows.length !== options.taskCount) {
    throw new Error(`Requested ${options.taskCount} SWE-bench tasks but selected ${rows.length}`);
  }
  const evalSnapshot = createEvalCatalogSnapshot({
    routerId: options.routerId,
    capturedAt: nowIso(),
    catalog: experiment.publicEvalCatalog,
  });
  const evalPermutations = rows.map((_, index) =>
    createEvalPermutation({ snapshot: evalSnapshot, seed: options.seed + index }),
  );
  const manifest: GrpoRunManifest = {
    schemaVersion: 1,
    kind: "swebench_grpo_run",
    mode: options.mode,
    continueGrpoCheckpoint: options.continueGrpoCheckpoint,
    runId: options.runId,
    routerId: options.routerId,
    sourceRoutingStrategy: experiment.sourceRoutingStrategy,
    experimentRoutingStrategy: "slm",
    identityKind: options.identityKind,
    policyEndpoint: options.policyEndpoint,
    taskCount: options.taskCount,
    trajectoryCount: options.trajectoryCount,
    trajectoryConcurrency: options.trajectoryConcurrency,
    maxTurns: options.maxTurns,
    budgetUsd: options.budgetUsd,
    budgetScope: "model_provider_cost",
    seed: options.seed,
    preferenceBonusWeight: options.preferenceBonusWeight,
    preferredModels: options.preferredModels,
    routerHistoryCharBudget: options.routerHistoryCharBudget ?? null,
    dataset: DEFAULT_DATASET,
    config: DEFAULT_CONFIG,
    split: DEFAULT_SPLIT,
    policyAtLaunch: health,
    createdAt: nowIso(),
  };
  const frozenArtifacts = [
    [rowsPath, `${JSON.stringify(rows, null, 2)}\n`],
    [
      join(options.outDir, "instances.json"),
      `${JSON.stringify(
        rows.map((row, index) => ({
          index,
          instanceId: requiredRowString(row, "instance_id"),
        })),
        null,
        2,
      )}\n`,
    ],
    [evalSnapshotPath, `${JSON.stringify(evalSnapshot, null, 2)}\n`],
    [
      evalGroupsPath,
      `${evalPermutations.map((permutation) => JSON.stringify(permutation)).join("\n")}\n`,
    ],
  ] as const;
  const manifestContents = `${JSON.stringify(manifest, null, 2)}\n`;
  await Promise.all(
    frozenArtifacts.map(([path, contents]) => writeTextAtomically(path, contents)),
  );
  // The manifest is the commit marker for the frozen artifact set. A crash
  // before this write is a fresh run on restart; a visible manifest guarantees
  // every companion file was atomically installed first.
  await writeTextAtomically(manifestPath, manifestContents);
  return { rows, evalSnapshot, evalPermutations, policyAtLaunch: health };
}

async function selectedTaskRows(flags: Flags, taskCount: number): Promise<SwebenchTaskRow[]> {
  const selection = await rowSelectionForFlags(flags);
  const rowsFile = stringValueFlag(flags, "rows-file");
  const rowFileTemplate = stringValueFlag(flags, "row-file-template");
  if (rowsFile !== undefined && rowFileTemplate !== undefined) {
    throw new Error("Use only one of --rows-file and --row-file-template");
  }
  if (rowFileTemplate !== undefined) {
    if (!rowFileTemplate.includes("{instance_id}")) {
      throw new Error("--row-file-template must include {instance_id}");
    }
    const selectedIds = selection.instanceIds.slice(
      selection.offset,
      selection.offset + taskCount,
    );
    if (selectedIds.length === 0) {
      throw new Error("--row-file-template requires --instance-id or --instances-file");
    }
    return await Promise.all(
      selectedIds.map(async (instanceId) => {
        const path = resolve(rowFileTemplate.replaceAll("{instance_id}", instanceId));
        const rows = parseTaskRows(await readFile(path, "utf8"));
        const row = rows.find(
          (candidate) => requiredRowString(candidate, "instance_id") === instanceId,
        );
        if (row === undefined) {
          throw new Error(`Instance ${instanceId} was not found in ${path}`);
        }
        return row;
      }),
    );
  }
  if (rowsFile === undefined) {
    return await loadRows({
      ...selection,
      limit: taskCount,
      dataset: DEFAULT_DATASET,
      config: DEFAULT_CONFIG,
      split: DEFAULT_SPLIT,
    });
  }

  const source = parseTaskRows(await readFile(resolve(rowsFile), "utf8"));
  if (selection.instanceIds.length === 0) {
    return source.slice(selection.offset, selection.offset + taskCount);
  }
  const byId = new Map(source.map((row) => [requiredRowString(row, "instance_id"), row]));
  const selectedIds = selection.instanceIds.slice(selection.offset, selection.offset + taskCount);
  const missing = selectedIds.filter((instanceId) => !byId.has(instanceId));
  if (missing.length > 0) {
    throw new Error(`Instances ${missing.join(", ")} were not found in ${rowsFile}`);
  }
  return selectedIds.map((instanceId) => byId.get(instanceId) as SwebenchTaskRow);
}

async function prepareTask(args: {
  row: SwebenchTaskRow;
  index: number;
  outDir: string;
  uploadExcludes: string[];
  logger: ProgressLogger;
  statusPath: string;
}) {
  const modal: ModalSandboxConfig = {
    appName: DEFAULT_MODAL_APP,
    baseImage: OFFICIAL_SWEBENCH_PER_TASK_IMAGE,
    timeoutMs: DEFAULT_SANDBOX_SESSION_TIMEOUT_MS,
    workdir: OFFICIAL_SWEBENCH_INSTANCE_WORKDIR,
    snapshotTtlMs: DEFAULT_SWEBENCH_SNAPSHOT_TTL_MS,
  };
  return await prepareSwebenchTask({
    row: args.row,
    index: args.index,
    outDir: args.outDir,
    modal,
    uploadExcludes: args.uploadExcludes,
    snapshotCachePath: swebenchSnapshotCachePath(args.outDir),
    appendStatus: async (record) => await appendJsonl(args.statusPath, record),
    logger: args.logger,
  });
}

async function assertPolicyContinuity(
  options: RunGrpoOptions,
  rows: SwebenchTaskRow[],
  policyAtLaunch: GrpoPolicyHealth,
  policyClient: GrpoPolicyClient,
): Promise<void> {
  const completed: GrpoGroupResult[] = [];
  let sawGap = false;
  for (const row of rows) {
    const taskId = requiredRowString(row, "instance_id");
    const group = await readGroupResult(join(options.outDir, "tasks", taskId, "grpo"));
    if (group === undefined) {
      sawGap = true;
      continue;
    }
    if (sawGap) throw new Error("GRPO completed groups must form a contiguous task prefix");
    const expectedGroupVersion = options.mode === "train"
      ? completed.at(-1)?.nextPolicyVersion ?? policyAtLaunch.policyVersion
      : policyAtLaunch.policyVersion;
    if (group.policyVersion !== expectedGroupVersion) {
      throw new Error(
        `GRPO policy version chain is broken at ${group.groupId}: expected ${expectedGroupVersion}, got ${group.policyVersion}`,
      );
    }
    if (options.mode === "evaluation" && group.nextPolicyVersion !== expectedGroupVersion) {
      throw new Error(`GRPO evaluation group ${group.groupId} changed the policy version`);
    }
    completed.push(group);
  }

  const health = await policyClient.health();
  if (!health.healthy) {
    throw new Error(`GRPO policy server is unhealthy: ${health.error ?? "unknown error"}`);
  }
  const expectedVersion = options.mode === "train"
    ? completed.at(-1)?.nextPolicyVersion ?? policyAtLaunch.policyVersion
    : policyAtLaunch.policyVersion;
  if (health.policyVersion === expectedVersion) return;

  const nextRow = rows[completed.length];
  const nextGroupDir = nextRow === undefined
    ? undefined
    : join(
        options.outDir,
        "tasks",
        requiredRowString(nextRow, "instance_id"),
        "grpo",
      );
  const updateMayBeAcknowledgedBeforeResult =
    health.policyVersion === expectedVersion + 1 &&
    nextGroupDir !== undefined &&
    (await pathExists(join(nextGroupDir, "policy-update-request.json")));
  if (!updateMayBeAcknowledgedBeforeResult) {
    throw new Error(
      `GRPO policy server is v${health.policyVersion}, but completed groups require v${expectedVersion}`,
    );
  }
}

async function assertEvaluationPolicyVersion(
  policyClient: GrpoPolicyClient,
  expectedVersion: number,
): Promise<void> {
  const health = await policyClient.health();
  if (!health.healthy) {
    throw new Error(`GRPO policy server is unhealthy: ${health.error ?? "unknown error"}`);
  }
  if (health.policyVersion !== expectedVersion) {
    throw new Error(
      `GRPO evaluation expected fixed policy v${expectedVersion}, server is v${health.policyVersion}`,
    );
  }
}

export function resolveOptions(flags: Flags): RunGrpoOptions {
  const mode = booleanFlag(flags, "evaluation") ? "evaluation" : "train";
  const continueGrpoCheckpoint = booleanFlag(flags, "continue-grpo-checkpoint");
  const explicitRunId = stringValueFlag(flags, "run-id");
  const generatedRunId = explicitRunId ?? defaultRunId("swebench_grpo");
  const outDir = resolve(stringValueFlag(flags, "out-dir") ?? join("runs", generatedRunId));
  const runId = explicitRunId ?? basename(outDir);
  const taskCount = positiveSafeInteger(numberFlag(flags, "tasks") ?? DEFAULT_TASK_COUNT, "tasks");
  const minimumTaskCount = mode === "evaluation" ? 1 : 8;
  if (taskCount < minimumTaskCount || taskCount > 12) {
    throw new Error(
      `--tasks must be between ${minimumTaskCount} and 12 in ${mode} mode`,
    );
  }
  const trajectoryCount = positiveSafeInteger(
    numberFlag(flags, "trajectories") ?? (mode === "evaluation" ? 1 : DEFAULT_TRAJECTORY_COUNT),
    "trajectories",
  );
  const minimumTrajectoryCount = mode === "train" ? 2 : 1;
  if (trajectoryCount < minimumTrajectoryCount) {
    throw new Error(`--trajectories must be at least ${minimumTrajectoryCount}`);
  }
  const trajectoryConcurrency = positiveSafeInteger(
    numberFlag(flags, "trajectory-concurrency") ?? trajectoryCount,
    "trajectory-concurrency",
  );
  if (trajectoryConcurrency > trajectoryCount) {
    throw new Error("--trajectory-concurrency cannot exceed --trajectories");
  }
  const budgetUsd = numberFlag(flags, "budget-usd") ?? DEFAULT_BUDGET_USD;
  if (!Number.isFinite(budgetUsd) || budgetUsd <= 0) throw new Error("--budget-usd must be positive");
  const seed = positiveSafeInteger(numberFlag(flags, "seed") ?? DEFAULT_SEED, "seed");
  const preferenceBonusWeight = numberFlag(flags, "preference-bonus-weight") ?? 0;
  if (!Number.isFinite(preferenceBonusWeight) || preferenceBonusWeight < 0) {
    throw new Error("--preference-bonus-weight must be finite and non-negative");
  }
  const preferredModels = stringListFlag(flags, "preferred-models");
  if (preferenceBonusWeight > 0 && preferredModels.length === 0) {
    throw new Error("--preference-bonus-weight requires --preferred-models");
  }
  const routerHistoryCharBudgetFlag = numberFlag(flags, "router-history-char-budget");
  const routerHistoryCharBudget = routerHistoryCharBudgetFlag === undefined
    ? undefined
    : positiveSafeInteger(routerHistoryCharBudgetFlag, "router-history-char-budget");
  if (routerHistoryCharBudget !== undefined && routerHistoryCharBudget < 512) {
    throw new Error("--router-history-char-budget must be at least 512");
  }
  const maxTurns = positiveSafeInteger(
    numberFlag(flags, "max-turns") ?? DEFAULT_SWEBENCH_MAX_TURNS,
    "max-turns",
  );
  const policyTimeoutMs = positiveSafeInteger(
    numberFlag(flags, "policy-timeout-ms") ?? DEFAULT_POLICY_TIMEOUT_MS,
    "policy-timeout-ms",
  );
  const organizationId = stringFlag(flags, "organization-id");
  const apiKeyEnv = stringFlag(flags, "api-key-env") ?? "DARI_ROUTER_API_KEY";
  const policyTokenEnv = stringFlag(flags, "policy-token-env") ?? "GRPO_POLICY_TOKEN";
  const apiKey = organizationId ? undefined : process.env[apiKeyEnv];
  const policyBearerToken = process.env[policyTokenEnv];
  if (!organizationId && !apiKey) {
    throw new Error(`Missing --organization-id and ${apiKeyEnv} is not set`);
  }
  return {
    mode,
    continueGrpoCheckpoint,
    routerId: requiredStringFlag(flags, "router-id"),
    identity: organizationId ? { organizationId } : { apiKey: apiKey as string },
    identityKind: organizationId ? "organization_id" : "api_key",
    policyEndpoint: requiredStringFlag(flags, "policy-endpoint").replace(/\/$/, ""),
    policyBearerToken,
    policyTimeoutMs,
    runId,
    outDir,
    taskCount,
    trajectoryCount,
    trajectoryConcurrency,
    maxTurns,
    budgetUsd,
    seed,
    preferenceBonusWeight,
    preferredModels,
    routerHistoryCharBudget,
    verbose: booleanFlag(flags, "verbose"),
  };
}

function assertResumeManifest(manifest: GrpoRunManifest, options: RunGrpoOptions): void {
  const requested = {
    mode: options.mode,
    continueGrpoCheckpoint: options.continueGrpoCheckpoint,
    runId: options.runId,
    routerId: options.routerId,
    identityKind: options.identityKind,
    policyEndpoint: options.policyEndpoint,
    taskCount: options.taskCount,
    trajectoryCount: options.trajectoryCount,
    trajectoryConcurrency: options.trajectoryConcurrency,
    maxTurns: options.maxTurns,
    budgetUsd: options.budgetUsd,
    seed: options.seed,
    preferenceBonusWeight: options.preferenceBonusWeight,
    preferredModels: options.preferredModels,
    routerHistoryCharBudget: options.routerHistoryCharBudget ?? null,
  };
  const recorded = Object.fromEntries(Object.keys(requested).map((key) => {
    if (key === "mode") return [key, manifest.mode ?? "train"];
    if (key === "continueGrpoCheckpoint") return [key, manifest.continueGrpoCheckpoint ?? false];
    if (key === "preferenceBonusWeight") return [key, manifest.preferenceBonusWeight ?? 0];
    if (key === "preferredModels") return [key, manifest.preferredModels ?? []];
    if (key === "routerHistoryCharBudget") return [key, manifest.routerHistoryCharBudget ?? null];
    return [key, manifest[key as keyof GrpoRunManifest]];
  }));
  if (
    manifest.schemaVersion !== 1 ||
    manifest.kind !== "swebench_grpo_run" ||
    JSON.stringify(recorded) !== JSON.stringify(requested)
  ) {
    throw new Error("Existing GRPO run manifest does not match requested options");
  }
  if (
    options.mode === "train" &&
    !options.continueGrpoCheckpoint &&
    manifest.policyAtLaunch.initialization !== "base_model"
  ) {
    throw new Error("Existing GRPO run was not initialized from the base model");
  }
  if (
    options.mode === "train" &&
    options.continueGrpoCheckpoint &&
    manifest.policyAtLaunch.initialization !== "resumed_checkpoint"
  ) {
    throw new Error("Existing continued GRPO run was not initialized from a GRPO checkpoint");
  }
  if (manifest.experimentRoutingStrategy !== "slm") {
    throw new Error("Existing GRPO run did not use selector routing state");
  }
  if (manifest.budgetScope !== "model_provider_cost") {
    throw new Error("Existing GRPO run did not use the model provider cost budget scope");
  }
}

function shouldStopBeforeNextGroup(groups: GrpoGroupResult[], budgetUsd: number): boolean {
  if (groups.length === 0) return false;
  const spent = groups.reduce((total, group) => total + group.totalCostUsd, 0);
  return spent + maximumObservedGroupCost(groups) > budgetUsd;
}

function maximumObservedGroupCost(groups: GrpoGroupResult[]): number {
  return Math.max(0, ...groups.map((group) => group.totalCostUsd));
}

function runSummary(
  options: RunGrpoOptions,
  selectedTaskCount: number,
  groups: GrpoGroupResult[],
  status: GrpoRunSummary["status"],
  error?: string,
): GrpoRunSummary {
  return {
    schemaVersion: 1,
    kind: "swebench_grpo_run_summary",
    mode: options.mode,
    runId: options.runId,
    status,
    completedTaskCount: groups.length,
    selectedTaskCount,
    totalProviderCostUsd: groups.reduce((total, group) => total + group.totalCostUsd, 0),
    budgetUsd: options.budgetUsd,
    budgetScope: "model_provider_cost",
    lastPolicyVersion: groups.at(-1)?.nextPolicyVersion ?? 0,
    groups,
    ...(error === undefined ? {} : { error }),
    updatedAt: nowIso(),
  };
}

async function writeSummary(outDir: string, summary: GrpoRunSummary): Promise<void> {
  await writeTextAtomically(join(outDir, "summary.json"), `${JSON.stringify(summary, null, 2)}\n`);
}

async function readGroupResult(outDir: string): Promise<GrpoGroupResult | undefined> {
  const path = join(outDir, "group-result.json");
  return (await pathExists(path)) ? await readJson<GrpoGroupResult>(path) : undefined;
}

async function groupCompletedTurns(outDir: string, trajectoryCount: number): Promise<number> {
  let total = 0;
  for (let index = 0; index < trajectoryCount; index += 1) {
    const path = join(
      outDir,
      "trajectory-results",
      `rollout-${String(index + 1).padStart(3, "0")}.json`,
    );
    if (!(await pathExists(path))) continue;
    const parsed = await readJson<unknown>(path);
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) continue;
    const record = (parsed as Record<string, unknown>)["record"];
    if (typeof record !== "object" || record === null || Array.isArray(record)) continue;
    const turns = (record as Record<string, unknown>)["turns"];
    if (typeof turns === "number" && Number.isSafeInteger(turns) && turns >= 0) total += turns;
  }
  return total;
}

function isIncompleteTrajectoryError(error: unknown): error is Error {
  return error instanceof Error &&
    /^GRPO trajectory rollout-\d+ has no trusted verifier outcome \((?:model_error|turn_error)\)$/.test(
      error.message,
    );
}

async function readJson<T>(path: string): Promise<T> {
  return JSON.parse(await readFile(path, "utf8")) as T;
}

async function readJsonl<T>(path: string): Promise<T[]> {
  return (await readFile(path, "utf8"))
    .split(/\r?\n/)
    .filter(Boolean)
    .map((line) => JSON.parse(line) as T);
}

async function pathExists(path: string): Promise<boolean> {
  try {
    await access(path);
    return true;
  } catch (error) {
    if (
      typeof error === "object" &&
      error !== null &&
      "code" in error &&
      error.code === "ENOENT"
    ) {
      return false;
    }
    throw error;
  }
}

function positiveSafeInteger(value: number, flag: string): number {
  if (!Number.isSafeInteger(value) || value <= 0) {
    throw new Error(`--${flag} must be a positive safe integer`);
  }
  return value;
}

if (isMainModule(import.meta.url)) {
  main(process.argv.slice(2)).catch((error) => {
    process.stderr.write(`${error instanceof Error ? error.stack ?? error.message : String(error)}\n`);
    process.exit(1);
  });
}
