import { readFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { isDeepStrictEqual } from "node:util";

import type { AnonymousEvalScoreFormat } from "@mupt-ai/dari-router/policy-engine";

import { isHarborRow } from "../../adapters/harbor/harbor_rows.js";
import {
  interleaveTaskRows,
  selectHarborTaskRows,
} from "../../adapters/harbor/harbor_tasks.js";
import {
  DEFAULT_CONFIG,
  DEFAULT_DATASET,
  DEFAULT_SPLIT,
} from "../../adapters/swebench/defaults.js";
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
  type GrpoEvalStrata,
} from "../../orchestration/evalPermutation.js";
import { readCompletedGroup } from "../../orchestration/groupArtifacts.js";
import type { GrpoGroupResult } from "../../orchestration/groupTypes.js";
import { GrpoPolicyClient } from "../../orchestration/policyClient.js";
import type { GrpoPolicyHealth } from "../../orchestration/policyProtocol.js";
import type { ProductionRoutingExperiment } from "../../routing/productionRouting.js";
import {
  pathExists,
  readJson,
  readJsonl,
  writeTextAtomically,
} from "../../storage/json.js";
import { createRng, sampleWithoutReplacement } from "../../utils/random.js";
import { nowIso } from "../../utils/time.js";
import { stringValueFlag, type Flags } from "../args.js";
import { rowSelectionForFlags } from "./flags.js";
import { loadRows } from "./rows.js";
import type { RunGrpoOptions } from "./run-options.js";

export interface GrpoRunState {
  rows: SwebenchTaskRow[];
  evalPermutations: GrpoEvalPermutation[];
  policyAtLaunch: GrpoPolicyHealth;
}

interface GrpoRunManifest {
  schemaVersion: 1 | 2 | 3 | 4;
  kind: "swebench_grpo_run";
  mode: "train" | "evaluation";
  continueGrpoCheckpoint: boolean;
  runId: string;
  routerId: string;
  sourceRoutingStrategy: string | null;
  frozenResolveSha256?: string | null;
  groupPlanSha256?: string;
  experimentRoutingStrategy: "dari";
  identityKind: "organization_id";
  policyEndpoint: string;
  taskCount: number;
  trajectoryCount: number;
  trajectoryConcurrency: number;
  maxTurns: number;
  budgetUsd: number;
  budgetScope: "model_provider_cost";
  seed: number;
  groupSeeds: number[];
  agentStepPenaltyWeight: number;
  leaseTurns: number[];
  decisionTurnLag: number;
  evalScoreFormat: AnonymousEvalScoreFormat;
  agentStepPenaltyBasis: "extra_model_calls";
  thinkingTokenPenaltyWeight: number;
  preferenceBonusWeight: number;
  preferredModels: string[];
  routerHistoryCharBudget: number | null;
  dataset: string;
  config: string;
  split: string;
  // Present only on mixed-source runs so pure SWE-bench manifests stay
  // byte-compatible with earlier runs.
  harborTaskCount?: number;
  harborDataset?: string;
  harborRevision?: string;
  // Present only on multi-candidate-set runs.
  candidateSets?: Array<{ key: string; sha256: string }>;
  setsPerTask?: number;
  // Present only when the run draws from a frozen relevant/distractor pool.
  evalPoolSha256?: string;
  evalPoolRelevantIds?: string[];
  evalPoolDistractorIds?: string[];
  evalPoolRelevantRange?: [number, number];
  evalPoolDistractorRange?: [number, number];
  // Present only when the snapshot catalog was overridden via --eval-catalog
  // (multi-set runs use the frozen union catalog).
  evalCatalogSha256?: string;
  policyAtLaunch: GrpoPolicyHealth;
  createdAt: string;
}

export async function loadOrCreateRunState(
  options: RunGrpoOptions,
  flags: Flags,
  experiment: ProductionRoutingExperiment,
  policyClient: GrpoPolicyClient,
): Promise<GrpoRunState> {
  const paths = runArtifactPaths(options.outDir);
  if (await pathExists(paths.manifest)) {
    return await loadRunState(paths, options, experiment);
  }

  const policyAtLaunch = await policyClient.health();
  assertPolicyAtLaunch(options, policyAtLaunch);
  const rows = options.groupPlan === undefined
    ? await selectAndExpandRows(options, flags)
    : options.groupPlan.rows.map((row) => ({ ...row }));
  if (rows.length !== options.totalTaskCount) {
    throw new Error(
      `Selected ${rows.length} task groups but the run expects ${options.totalTaskCount}`,
    );
  }

  // Multi-set runs must pass --eval-catalog: each set's resolve filters the
  // public catalog to its own models, so a single set's catalog would leave
  // the other sets' candidates without score rows on every sampled card.
  const evalSnapshot = createEvalCatalogSnapshot({
    routerId: options.routerId,
    capturedAt: nowIso(),
    catalog: poolFilteredCatalog(
      options.evalCatalog?.catalog ?? experiment.publicEvalCatalog,
      options,
    ),
  });
  const strata = evalStrataForOptions(options);
  const evalPermutations = rows.map((_, index) => {
    const groupSeed = options.groupSeeds[index];
    if (groupSeed === undefined) {
      throw new Error(`Missing group seed for task index ${index}`);
    }
    return createEvalPermutation({
      snapshot: evalSnapshot,
      seed: groupSeed,
      ...(strata === undefined ? {} : { strata }),
    });
  });
  const manifest = createRunManifest(
    options,
    experiment,
    policyAtLaunch,
    harborRevisionOfRows(rows.filter(isHarborRow)),
  );
  await writeNewRunArtifacts(paths, rows, evalSnapshot, evalPermutations, manifest);
  return { rows, evalPermutations, policyAtLaunch };
}

async function selectAndExpandRows(
  options: RunGrpoOptions,
  flags: Flags,
): Promise<SwebenchTaskRow[]> {
  const swebenchRows = await selectTaskRows(flags, options.taskCount);
  if (swebenchRows.length !== options.taskCount) {
    throw new Error(
      `Requested ${options.taskCount} SWE-bench tasks but selected ${swebenchRows.length}`,
    );
  }
  const harborRows = options.harborTaskCount === 0
    ? []
    : await selectHarborTaskRows({
        dataset: options.harborDataset,
        count: options.harborTaskCount,
        seed: options.seed,
      });
  return expandRowsAcrossCandidateSets(interleaveTaskRows(swebenchRows, harborRows), options);
}

async function loadRunState(
  paths: ReturnType<typeof runArtifactPaths>,
  options: RunGrpoOptions,
  experiment: ProductionRoutingExperiment,
): Promise<GrpoRunState> {
  const manifest = await readJson<GrpoRunManifest>(paths.manifest);
  assertRunManifest(manifest, options, experiment);
  assertPolicyAtLaunch(options, manifest.policyAtLaunch);
  const rows = await readJson<SwebenchTaskRow[]>(paths.rows);
  const evalPermutations = await readJsonl<GrpoEvalPermutation>(paths.evalGroups);
  if (rows.length !== options.totalTaskCount || evalPermutations.length !== rows.length) {
    throw new Error("Frozen GRPO task/eval artifacts do not match the run manifest");
  }
  assertGroupPlanRows(rows, options);
  assertFrozenTaskSources(rows, options, manifest.harborRevision);
  const mismatchedSeedIndex = evalPermutations.findIndex(
    (permutation, index) => permutation.seed !== manifest.groupSeeds[index],
  );
  if (mismatchedSeedIndex !== -1) {
    throw new Error(
      `Frozen GRPO eval permutation seed at task index ${mismatchedSeedIndex} ` +
        "does not match the run manifest",
    );
  }
  return { rows, evalPermutations, policyAtLaunch: manifest.policyAtLaunch };
}

function assertGroupPlanRows(rows: SwebenchTaskRow[], options: RunGrpoOptions): void {
  if (options.groupPlan === undefined) return;
  const planRows = options.groupPlan.rows;
  const mismatchIndex = rows.findIndex(
    (row, index) => !isDeepStrictEqual(row, planRows[index]),
  );
  if (mismatchIndex !== -1) {
    throw new Error(
      `Frozen GRPO task at index ${mismatchIndex} does not match the immutable group plan`,
    );
  }
}

function assertPolicyAtLaunch(options: RunGrpoOptions, health: GrpoPolicyHealth): void {
  if (!health.healthy) {
    throw new Error(`GRPO policy server is unhealthy: ${health.error ?? "unknown error"}`);
  }
  if (options.mode !== "train") return;
  if (options.continueGrpoCheckpoint) {
    if (health.initialization !== "resumed_checkpoint") {
      throw new Error(
        `Continued GRPO training requires a durable GRPO checkpoint; got ${health.initialization}`,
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
      `New GRPO run requires a clean base-model policy server; got ${health.initialization}, ` +
        `policy v${health.policyVersion}, ${health.appliedUpdateCount} applied updates`,
    );
  }
}

function createRunManifest(
  options: RunGrpoOptions,
  experiment: ProductionRoutingExperiment,
  policyAtLaunch: GrpoPolicyHealth,
  harborRevision: string | undefined,
): GrpoRunManifest {
  if (options.harborTaskCount > 0 && harborRevision === undefined) {
    throw new Error("Mixed-source GRPO runs require a pinned Harbor dataset revision");
  }
  return {
    schemaVersion: 4,
    kind: "swebench_grpo_run",
    mode: options.mode,
    continueGrpoCheckpoint: options.continueGrpoCheckpoint,
    runId: options.runId,
    routerId: options.routerId,
    sourceRoutingStrategy: experiment.sourceRoutingStrategy,
    frozenResolveSha256: options.frozenResolveSha256 ?? null,
    ...(options.groupPlan === undefined ? {} : { groupPlanSha256: options.groupPlan.sha256 }),
    experimentRoutingStrategy: "dari",
    identityKind: "organization_id",
    policyEndpoint: options.policyEndpoint,
    taskCount: options.taskCount,
    trajectoryCount: options.trajectoryCount,
    trajectoryConcurrency: options.trajectoryConcurrency,
    maxTurns: options.maxTurns,
    budgetUsd: options.budgetUsd,
    budgetScope: "model_provider_cost",
    seed: options.seed,
    groupSeeds: options.groupSeeds,
    agentStepPenaltyWeight: options.agentStepPenaltyWeight,
    leaseTurns: options.leaseTurns,
    decisionTurnLag: options.decisionTurnLag,
    evalScoreFormat: options.evalScoreFormat,
    agentStepPenaltyBasis: "extra_model_calls",
    thinkingTokenPenaltyWeight: options.thinkingTokenPenaltyWeight,
    preferenceBonusWeight: options.preferenceBonusWeight,
    preferredModels: options.preferredModels,
    routerHistoryCharBudget: options.routerHistoryCharBudget ?? null,
    dataset: DEFAULT_DATASET,
    config: DEFAULT_CONFIG,
    split: DEFAULT_SPLIT,
    ...(options.harborTaskCount === 0
      ? {}
      : {
          harborTaskCount: options.harborTaskCount,
          harborDataset: options.harborDataset,
          ...(harborRevision === undefined ? {} : { harborRevision }),
        }),
    ...(options.candidateSets === undefined
      ? {}
      : {
          candidateSets: options.candidateSets.map((set) => ({ key: set.key, sha256: set.sha256 })),
          setsPerTask: options.setsPerTask,
        }),
    ...(options.evalPool === undefined
      ? {}
      : {
          evalPoolSha256: options.evalPool.sha256,
          evalPoolRelevantIds: options.evalPool.relevantIds,
          evalPoolDistractorIds: options.evalPool.distractorIds,
          evalPoolRelevantRange: options.evalPool.relevantRange,
          evalPoolDistractorRange: options.evalPool.distractorRange,
        }),
    ...(options.evalCatalog === undefined
      ? {}
      : { evalCatalogSha256: options.evalCatalog.sha256 }),
    policyAtLaunch,
    createdAt: nowIso(),
  };
}

/**
 * Expands each base task into one group per assigned candidate set, epoch-major:
 * every task runs once (each under its first assigned set) before any task
 * repeats, so early policy updates see the whole task distribution. Assignment
 * is a seeded draw of `setsPerTask` distinct sets per base task.
 */
export function expandRowsAcrossCandidateSets(
  baseRows: SwebenchTaskRow[],
  options: Pick<RunGrpoOptions, "candidateSets" | "setsPerTask" | "seed">,
): SwebenchTaskRow[] {
  if (options.candidateSets === undefined) return baseRows;
  const keys = options.candidateSets.map((set) => set.key);
  const assignments = baseRows.map((_, index) =>
    sampleWithoutReplacement(keys, options.setsPerTask, createRng(options.seed * 1_000_003 + index)),
  );
  const rows: SwebenchTaskRow[] = [];
  for (let epoch = 0; epoch < options.setsPerTask; epoch += 1) {
    for (const [index, row] of baseRows.entries()) {
      rows.push({ ...row, _candidate_set: assignments[index]![epoch] });
    }
  }
  return rows;
}

/** Directory/continuity key: the task id, set-suffixed on multi-set runs. */
export function rowTaskKey(row: SwebenchTaskRow): string {
  const instanceId = requiredRowString(row, "instance_id");
  const set = row["_candidate_set"];
  return typeof set === "string" && set.length > 0 ? `${instanceId}--${set}` : instanceId;
}

/**
 * Restricts the snapshot to the frozen pool so an eval outside it can never
 * be sampled, and fails loudly when a pool id is not in the catalog.
 */
function poolFilteredCatalog(
  catalog: ProductionRoutingExperiment["publicEvalCatalog"],
  options: RunGrpoOptions,
): ProductionRoutingExperiment["publicEvalCatalog"] {
  if (options.evalPool === undefined) return catalog;
  const poolIds = new Set([...options.evalPool.relevantIds, ...options.evalPool.distractorIds]);
  const filtered = catalog.filter((card) => typeof card["id"] === "string" && poolIds.has(card["id"] as string));
  const found = new Set(filtered.map((card) => card["id"] as string));
  const missing = [...poolIds].filter((id) => !found.has(id));
  if (missing.length > 0) {
    throw new Error(`Eval pool ids are not in the public eval catalog: ${missing.join(", ")}`);
  }
  return filtered;
}

function evalStrataForOptions(options: RunGrpoOptions): GrpoEvalStrata | undefined {
  if (options.evalPool === undefined) return undefined;
  return {
    relevantIds: options.evalPool.relevantIds,
    distractorIds: options.evalPool.distractorIds,
    relevantRange: options.evalPool.relevantRange,
    distractorRange: options.evalPool.distractorRange,
  };
}

function harborRevisionOfRows(rows: SwebenchTaskRow[]): string | undefined {
  const revision = rows[0]?.["_harbor_revision"];
  return typeof revision === "string" ? revision : undefined;
}

/**
 * A resumed run's frozen rows must carry exactly the source mix the manifest
 * and options describe: matching lengths alone would let a rewritten
 * selected-rows.json resume with the wrong task sources, dataset, or revision.
 */
export function assertFrozenTaskSources(
  rows: SwebenchTaskRow[],
  options: RunGrpoOptions,
  harborRevision: string | undefined,
): void {
  const harborRows = rows.filter(isHarborRow);
  const expectedHarborRows = options.harborTaskCount * options.setsPerTask;
  if (harborRows.length !== expectedHarborRows) {
    throw new Error(
      `Frozen GRPO rows contain ${harborRows.length} Harbor task groups but the run ` +
        `expects ${expectedHarborRows}`,
    );
  }
  for (const row of harborRows) {
    if (row._harbor_dataset !== options.harborDataset) {
      throw new Error(
        `Frozen Harbor task ${row.instance_id} comes from ${row._harbor_dataset}, ` +
          `not the requested ${options.harborDataset}`,
      );
    }
    if (harborRevision !== undefined && row._harbor_revision !== harborRevision) {
      throw new Error(
        `Frozen Harbor task ${row.instance_id} is pinned to revision ` +
          `${row._harbor_revision}, but the run manifest pinned ${harborRevision}`,
      );
    }
  }
}

function assertRunManifest(
  manifest: GrpoRunManifest,
  options: RunGrpoOptions,
  experiment: ProductionRoutingExperiment,
): void {
  if (![1, 2, 3, 4].includes(manifest.schemaVersion)) {
    throw new Error("Existing GRPO run manifest has an unsupported schema version");
  }
  const expected = createRunManifest(
    options,
    experiment,
    manifest.policyAtLaunch,
    manifest.harborRevision,
  );
  const stableExpected = {
    ...expected,
    schemaVersion: manifest.schemaVersion,
    budgetUsd: manifest.budgetUsd,
    createdAt: manifest.createdAt,
  };
  // Manifests written before schema 3 never recorded the resolve hash, so a
  // frozen-resolve resume against them cannot be verified. Refuse instead of
  // silently accepting whatever file the caller passed; live resumes stay
  // comparable by dropping the field both sides never had.
  if (manifest.schemaVersion < 3) {
    if (options.frozenResolveSha256 !== undefined) {
      throw new Error(
        "Existing GRPO run manifest predates frozen-resolve pinning; verify the " +
          "resolve file is the original and add its frozenResolveSha256 to the " +
          "manifest (schemaVersion 3) before resuming",
      );
    }
    delete stableExpected.frozenResolveSha256;
  }
  // Lease fields arrived without a schema bump. Forgive their absence only
  // when the requested options are the per-turn defaults; a lease flag against
  // a pre-lease run must still mismatch.
  if (!("leaseTurns" in manifest) && expected.leaseTurns.length === 0) {
    delete (stableExpected as Partial<GrpoRunManifest>).leaseTurns;
  }
  if (!("decisionTurnLag" in manifest) && expected.decisionTurnLag === 0) {
    delete (stableExpected as Partial<GrpoRunManifest>).decisionTurnLag;
  }
  // Runs recorded before the eval score format existed always prompted with
  // candidate standing; only a raw-score resume against them must mismatch.
  if (!("evalScoreFormat" in manifest) && expected.evalScoreFormat === "standing") {
    delete (stableExpected as Partial<GrpoRunManifest>).evalScoreFormat;
  }
  if (JSON.stringify(manifest) !== JSON.stringify(stableExpected)) {
    throw new Error("Existing GRPO run manifest does not match requested options");
  }
}

async function writeNewRunArtifacts(
  paths: ReturnType<typeof runArtifactPaths>,
  rows: SwebenchTaskRow[],
  evalSnapshot: GrpoEvalCatalogSnapshot,
  evalPermutations: GrpoEvalPermutation[],
  manifest: GrpoRunManifest,
): Promise<void> {
  const artifacts = [
    [paths.rows, `${JSON.stringify(rows, null, 2)}\n`],
    [
      paths.instances,
      `${JSON.stringify(
        rows.map((row, index) => ({
          index,
          instanceId: requiredRowString(row, "instance_id"),
          taskKey: rowTaskKey(row),
          ...(typeof row["_candidate_set"] === "string"
            ? { candidateSet: row["_candidate_set"] }
            : {}),
        })),
        null,
        2,
      )}\n`,
    ],
    [paths.evalCatalog, `${JSON.stringify(evalSnapshot, null, 2)}\n`],
    [
      paths.evalGroups,
      `${evalPermutations.map((permutation) => JSON.stringify(permutation)).join("\n")}\n`,
    ],
  ] as const;
  await Promise.all(artifacts.map(([path, contents]) => writeTextAtomically(path, contents)));
  await writeTextAtomically(paths.manifest, `${JSON.stringify(manifest, null, 2)}\n`);
}

function runArtifactPaths(outDir: string) {
  return {
    manifest: join(outDir, "run-manifest.json"),
    rows: join(outDir, "selected-rows.json"),
    instances: join(outDir, "instances.json"),
    evalCatalog: join(outDir, "public-eval-catalog.json"),
    evalGroups: join(outDir, "eval-groups.jsonl"),
  };
}

async function selectTaskRows(flags: Flags, taskCount: number): Promise<SwebenchTaskRow[]> {
  const selection = await rowSelectionForFlags(flags);
  const rowsFile = stringValueFlag(flags, "rows-file");
  const rowFileTemplate = stringValueFlag(flags, "row-file-template");
  if (rowsFile !== undefined && rowFileTemplate !== undefined) {
    throw new Error("Use only one of --rows-file and --row-file-template");
  }
  if (rowFileTemplate !== undefined) {
    return await rowsFromTemplate(rowFileTemplate, selection.instanceIds, selection.offset, taskCount);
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
  return rowsFromFile(rowsFile, selection.instanceIds, selection.offset, taskCount);
}

async function rowsFromTemplate(
  template: string,
  instanceIds: string[],
  offset: number,
  taskCount: number,
): Promise<SwebenchTaskRow[]> {
  if (!template.includes("{instance_id}")) {
    throw new Error("--row-file-template must include {instance_id}");
  }
  const selectedIds = instanceIds.slice(offset, offset + taskCount);
  if (selectedIds.length === 0) {
    throw new Error("--row-file-template requires --instance-id or --instances-file");
  }
  return await Promise.all(
    selectedIds.map(async (instanceId) => {
      const path = resolve(template.replaceAll("{instance_id}", instanceId));
      const rows = parseTaskRows(await readFile(path, "utf8"));
      const row = rows.find(
        (candidate) => requiredRowString(candidate, "instance_id") === instanceId,
      );
      if (row === undefined) throw new Error(`Instance ${instanceId} was not found in ${path}`);
      return row;
    }),
  );
}

async function rowsFromFile(
  rowsFile: string,
  instanceIds: string[],
  offset: number,
  taskCount: number,
): Promise<SwebenchTaskRow[]> {
  const rows = parseTaskRows(await readFile(resolve(rowsFile), "utf8"));
  if (instanceIds.length === 0) return rows.slice(offset, offset + taskCount);
  const byId = new Map(rows.map((row) => [requiredRowString(row, "instance_id"), row]));
  const selectedIds = instanceIds.slice(offset, offset + taskCount);
  const missing = selectedIds.filter((instanceId) => !byId.has(instanceId));
  if (missing.length > 0) {
    throw new Error(`Instances ${missing.join(", ")} were not found in ${rowsFile}`);
  }
  return selectedIds.map((instanceId) => {
    const row = byId.get(instanceId);
    if (row === undefined) throw new Error(`Instance ${instanceId} was not found in ${rowsFile}`);
    return row;
  });
}

export async function assertPolicyContinuity(
  options: RunGrpoOptions,
  rows: SwebenchTaskRow[],
  policyAtLaunch: GrpoPolicyHealth,
  policyClient: GrpoPolicyClient,
): Promise<void> {
  const completed: GrpoGroupResult[] = [];
  let sawGap = false;
  for (const [index, row] of rows.entries()) {
    const taskId = rowTaskKey(row);
    const group = await readCompletedGroup(
      join(options.outDir, "tasks", taskId, "grpo"),
      taskGroupId(options.runId, index),
    );
    if (group === undefined) {
      sawGap = true;
      continue;
    }
    if (sawGap) throw new Error("GRPO completed groups must form a contiguous task prefix");
    const expectedVersion = options.mode === "train"
      ? completed.at(-1)?.nextPolicyVersion ?? policyAtLaunch.policyVersion
      : policyAtLaunch.policyVersion;
    if (group.policyVersion !== expectedVersion) {
      throw new Error(
        `GRPO policy version chain is broken at ${group.groupId}: ` +
          `expected ${expectedVersion}, got ${group.policyVersion}`,
      );
    }
    if (options.mode === "evaluation" && group.nextPolicyVersion !== expectedVersion) {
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
    : join(options.outDir, "tasks", rowTaskKey(nextRow), "grpo");
  const updateMayBeAhead =
    health.policyVersion === expectedVersion + 1 &&
    nextGroupDir !== undefined &&
    (await pathExists(join(nextGroupDir, "policy-update-request.json")));
  if (!updateMayBeAhead) {
    throw new Error(
      `GRPO policy server is v${health.policyVersion}, but completed groups require v${expectedVersion}`,
    );
  }
}

export async function assertEvaluationPolicyVersion(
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

export function taskGroupId(runId: string, index: number): string {
  return `${runId}-task-${String(index + 1).padStart(3, "0")}`;
}
