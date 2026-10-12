// Frozen run state: the config, evals, and task groups a run was created with.
// Re-running the same command against the same output directory resumes; any
// change to what defines the run is refused.
import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { join, relative } from "node:path";
import { isDeepStrictEqual } from "node:util";

import {
  requiredRowString,
  type SwebenchTaskRow,
} from "../adapters/swebench/swebench_rows.js";
import type { RunConfig } from "../config.js";
import { parseEvalsFile, withEvalNoise, type RouterEvalCard } from "../evals.js";
import type { GrpoPolicyClient } from "../orchestration/policyClient.js";
import type {
  GrpoPolicyHealth,
  GrpoPolicyUpdateResult,
} from "../orchestration/policyProtocol.js";
import type { JsonObject } from "../types.js";
import { pathExists, readJson, writeTextAtomically } from "../storage/json.js";
import { nowIso } from "../utils/time.js";
import { taskRowsForEnvironments } from "./environments.js";

export interface RunOptions {
  config: RunConfig;
  // The config file's directory; the manifest records paths relative to it so
  // a run resumes from another checkout or machine.
  configDir: string;
  // sha256 of the frozen resolve bytes the experiment loaded; null for a live
  // router.
  frozenResolveSha256: string | null;
  outDir: string;
  runId: string;
  mode: "train" | "evaluation";
  // Train from a resumed GRPO checkpoint instead of a clean base model.
  continueCheckpoint: boolean;
}

export interface TaskGroup {
  taskKey: string;
  seed: number;
  row: SwebenchTaskRow;
  // The evals this group's policy sees, with the group's seeded noise.
  evals: RouterEvalCard[];
}

export interface RunState {
  groups: TaskGroup[];
  policyAtLaunch: GrpoPolicyHealth;
}

interface RunManifest {
  schemaVersion: 1;
  kind: "grpo_run";
  runId: string;
  mode: RunOptions["mode"];
  continueCheckpoint: boolean;
  // budgetUsd, policy, and concurrentGroups are left out: raising the
  // budget, moving the policy endpoint, or running more groups at once does
  // not change what the run is.
  config: Omit<RunConfig, "budgetUsd" | "policy" | "concurrentGroups">;
  frozenResolveSha256: string | null;
  // Pins groups.json (tasks, seeds, per-group noisy evals) against edits.
  groupsSha256: string;
  policyAtLaunch: GrpoPolicyHealth;
  createdAt: string;
}

export async function loadOrCreateRunState(
  options: RunOptions,
  policyClient: GrpoPolicyClient,
): Promise<RunState> {
  const paths = runPaths(options.outDir);
  const evals = parseEvalsFile(JSON.parse(await readFile(options.config.evals.path, "utf8")));
  if (await pathExists(paths.manifest)) {
    const manifest = await readJson<RunManifest>(paths.manifest);
    const expected = createManifest(options, manifest.policyAtLaunch, manifest.groupsSha256);
    // Manifests written before concurrentGroups was left out still carry it.
    const { concurrentGroups: _concurrentGroups, ...storedConfig } =
      manifest.config as RunManifest["config"] & { concurrentGroups?: number };
    if (!isDeepStrictEqual(
      { ...manifest, config: storedConfig, createdAt: "" },
      { ...expected, createdAt: "" },
    )) {
      throw new Error(
        `${paths.manifest} was created with a different config, mode, or router; ` +
          "use a new --out-dir",
      );
    }
    if (!isDeepStrictEqual(await readJson(paths.evals), evals)) {
      throw new Error(
        `${options.config.evals.path} changed since the run started; use a new --out-dir`,
      );
    }
    const groupsText = await readFile(paths.groups, "utf8");
    if (sha256(groupsText) !== manifest.groupsSha256) {
      throw new Error(`${paths.groups} changed since the run started; use a new --out-dir`);
    }
    return {
      groups: JSON.parse(groupsText) as TaskGroup[],
      policyAtLaunch: manifest.policyAtLaunch,
    };
  }

  const policyAtLaunch = await policyClient.health();
  assertPolicyAtLaunch(options, policyAtLaunch);
  const rows = await taskRowsForEnvironments(
    options.config.environments,
    options.outDir,
    options.config.seed,
  );
  const groups = taskGroups(rows, evals, options.config);
  const groupsText = `${JSON.stringify(groups, null, 2)}\n`;
  const manifest = createManifest(options, policyAtLaunch, sha256(groupsText));
  await writeTextAtomically(paths.evals, `${JSON.stringify(evals, null, 2)}\n`);
  await writeTextAtomically(paths.groups, groupsText);
  // Written last: its presence is what marks the run as created.
  await writeTextAtomically(paths.manifest, `${JSON.stringify(manifest, null, 2)}\n`);
  return { groups, policyAtLaunch };
}

// Every task once per epoch, epoch-major, so early updates see the whole task
// distribution before any task repeats.
export function taskGroups(
  rows: readonly SwebenchTaskRow[],
  evals: readonly RouterEvalCard[],
  config: Pick<RunConfig, "epochs" | "seed" | "evals">,
): TaskGroup[] {
  const groups: TaskGroup[] = [];
  for (let epoch = 0; epoch < config.epochs; epoch += 1) {
    for (const row of rows) {
      const instanceId = requiredRowString(row, "instance_id");
      const seed = config.seed + groups.length;
      groups.push({
        taskKey: config.epochs === 1 ? instanceId : `${instanceId}--epoch-${epoch + 1}`,
        seed,
        row,
        evals: withEvalNoise(evals, config.evals.noise, seed),
      });
    }
  }
  return groups;
}

function groupId(runId: string, index: number): string {
  return `${runId}-task-${String(index + 1).padStart(3, "0")}`;
}

function groupOutDir(outDir: string, group: TaskGroup): string {
  return join(outDir, "tasks", group.taskKey, "grpo");
}

function sha256(text: string): string {
  return createHash("sha256").update(text).digest("hex");
}

function createManifest(
  options: RunOptions,
  policyAtLaunch: GrpoPolicyHealth,
  groupsSha256: string,
): RunManifest {
  const {
    budgetUsd: _budgetUsd,
    policy: _policy,
    concurrentGroups: _concurrentGroups,
    ...config
  } = portableConfig(
    options.config,
    options.configDir,
  );
  return {
    schemaVersion: 1,
    kind: "grpo_run",
    runId: options.runId,
    mode: options.mode,
    continueCheckpoint: options.continueCheckpoint,
    config,
    frozenResolveSha256: options.frozenResolveSha256,
    groupsSha256,
    policyAtLaunch,
    createdAt: nowIso(),
  };
}

function portableConfig(config: RunConfig, configDir: string): RunConfig {
  const portable = (path: string) => relative(configDir, path);
  return {
    ...config,
    evals: { ...config.evals, path: portable(config.evals.path) },
    router: "frozenResolve" in config.router
      ? { frozenResolve: portable(config.router.frozenResolve) }
      : config.router,
    environments: config.environments.map((environment) =>
      "path" in environment ? { ...environment, path: portable(environment.path) } : environment,
    ),
  };
}

function assertPolicyAtLaunch(options: RunOptions, health: GrpoPolicyHealth): void {
  if (!health.healthy) {
    throw new Error(`GRPO policy server is unhealthy: ${health.error ?? "unknown error"}`);
  }
  if (options.mode !== "train") return;
  if (options.continueCheckpoint) {
    if (health.initialization !== "resumed_checkpoint") {
      throw new Error(
        `--continue-checkpoint requires a policy server resumed from a GRPO checkpoint; got ${health.initialization}`,
      );
    }
    return;
  }
  if (
    health.initialization !== "base_model" ||
    health.policyVersion !== 0 ||
    health.appliedUpdateCount !== 0
  ) {
    throw new Error(
      `A new GRPO run requires a clean base-model policy server; got ${health.initialization}, ` +
        `policy v${health.policyVersion}, ${health.appliedUpdateCount} applied updates ` +
        "(pass --continue-checkpoint to keep training a checkpoint)",
    );
  }
}

export interface GroupRef {
  index: number;
  groupId: string;
  outDir: string;
  group: TaskGroup;
}

export function groupRefs(options: RunOptions, state: Pick<RunState, "groups">): GroupRef[] {
  return state.groups.map((group, index) => ({
    index,
    groupId: groupId(options.runId, index),
    outDir: groupOutDir(options.outDir, group),
    group,
  }));
}

// Written before an update is sent; the groups it consumes and the version
// it trains from. An update with a plan but no result is in flight.
export interface UpdatePlan extends JsonObject {
  schemaVersion: 1;
  kind: "grpo_update_plan";
  updateId: string;
  groupIds: string[];
  policyVersion: number;
  decisionCount: number;
  // Decisions sampled more than maxPolicyLag versions before policyVersion.
  staleDecisionCount: number;
  createdAt: string;
}

export interface UpdateRecord extends UpdatePlan {
  nextPolicyVersion: number;
  policyUpdate: GrpoPolicyUpdateResult | null;
}

export function updateDir(outDir: string, number: number): string {
  return join(outDir, "updates", `update-${String(number).padStart(4, "0")}`);
}

export function updateId(runId: string, number: number): string {
  return `${runId}-update-${String(number).padStart(4, "0")}`;
}

// Completed updates in order, plus the one in flight (a plan without a
// result), which can only ever be the last.
export async function readUpdates(outDir: string, runId: string): Promise<{
  completed: UpdateRecord[];
  inFlight: UpdatePlan | undefined;
}> {
  const completed: UpdateRecord[] = [];
  for (let number = 1; ; number += 1) {
    const dir = updateDir(outDir, number);
    if (!(await pathExists(join(dir, "plan.json")))) return { completed, inFlight: undefined };
    const plan = checkedPlan(await readJson<UpdatePlan>(join(dir, "plan.json")), runId, number);
    if (!(await pathExists(join(dir, "result.json")))) return { completed, inFlight: plan };
    const result = checkedPlan(await readJson<UpdateRecord>(join(dir, "result.json")), runId, number);
    if (
      result.policyVersion !== plan.policyVersion ||
      JSON.stringify(result.groupIds) !== JSON.stringify(plan.groupIds)
    ) {
      throw new Error(`${dir}/result.json does not match its plan`);
    }
    completed.push(result);
  }
}

// An update slot belongs to exactly one update id; anything else there was
// swapped in or left over from another run.
function checkedPlan<T extends UpdatePlan>(plan: T, runId: string, number: number): T {
  const expected = updateId(runId, number);
  if (
    plan.schemaVersion !== 1 ||
    plan.kind !== "grpo_update_plan" ||
    plan.updateId !== expected ||
    !Array.isArray(plan.groupIds) ||
    plan.groupIds.length === 0
  ) {
    throw new Error(`Update ${number} in this run is not ${expected}`);
  }
  return plan;
}

/**
 * Completed updates must chain policy versions from launch, and the server
 * must be at the version the next update trains from, or exactly one ahead
 * when the update in flight was applied before its result was written.
 */
export async function assertPolicyContinuity(
  options: RunOptions,
  state: RunState,
  policyClient: GrpoPolicyClient,
): Promise<void> {
  const { completed, inFlight } = await readUpdates(options.outDir, options.runId);
  let expectedVersion = state.policyAtLaunch.policyVersion;
  for (const update of completed) {
    if (update.policyVersion !== expectedVersion) {
      throw new Error(
        `GRPO policy version chain is broken at ${update.updateId}: ` +
          `expected ${expectedVersion}, got ${update.policyVersion}`,
      );
    }
    expectedVersion = update.nextPolicyVersion;
  }
  const health = await policyClient.health();
  if (!health.healthy) {
    throw new Error(`GRPO policy server is unhealthy: ${health.error ?? "unknown error"}`);
  }
  if (health.policyVersion === expectedVersion) return;
  if (inFlight !== undefined && health.policyVersion === expectedVersion + 1) return;
  throw new Error(
    `GRPO policy server is v${health.policyVersion}, but completed updates require v${expectedVersion}`,
  );
}

function runPaths(outDir: string) {
  return {
    manifest: join(outDir, "run-manifest.json"),
    evals: join(outDir, "evals.json"),
    groups: join(outDir, "groups.json"),
  };
}
