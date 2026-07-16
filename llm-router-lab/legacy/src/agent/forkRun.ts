import { readFile } from "node:fs/promises";
import { existsSync } from "node:fs";
import { defaultRunId } from "../utils/ids.js";
import { hashJson } from "../utils/hash.js";
import { DEFAULT_AGENT_INSTRUCTIONS } from "./defaults.js";
import { mapWithConcurrencySettled } from "../utils/concurrency.js";
import type { SandboxDecisionPathOutcome, SandboxForkOptions, SandboxForkResult, SandboxTrajectoryRecord } from "./types.js";
import type { RunTrajectoryOptions, RunTrajectoryResult } from "./trajectoryTypes.js";
import { emitProgress, shortErrorMessage } from "./progress.js";
import { initializeTreeSearchArtifacts, writeDecisionArtifacts, writeTrajectoryArtifacts } from "./treeArtifacts.js";
import { buildDecisionRecords } from "./decisions.js";
import { buildForkPlans, nonBestModels, normalizeModels, sampledForkTurnIndices } from "./trajectoryPlan.js";
import {
  combineTrajectoryResumeResult,
  loadSandboxTreeResumeState,
  planTrajectoryResume,
  type TrajectoryResumeDecision,
  type TrajectoryResumePlan,
} from "./trajectoryResume.js";
import {
  emitResumeDecisionProgress,
  normalizeForkSandboxConcurrency,
  normalizeForkSamplePct,
  normalizeRunOptions,
  retainedCorruptTrajectoryResult,
  runTrajectoryWithProgress,
  writeResumeDecisions,
  type SandboxCollectRuntime,
} from "./collectShared.js";
import { BASELINE_PATH_ID } from "./baselineRun.js";

/**
 * Runs suffix-owner fork rollouts against an existing completed baseline task
 * result. Every fork restores a baseline pre-turn snapshot and hands the whole
 * remaining suffix to one candidate model. Appends branch rows to the same
 * compact result/ contract and derives decisions.jsonl from path outcomes.
 */
export async function collectSandboxForks(options: SandboxForkOptions, runtime: SandboxCollectRuntime): Promise<SandboxForkResult> {
  const run = normalizeRunOptions({ ...options, resumeFromExisting: true });
  const manager = runtime.manager;
  const closeManager = runtime.closeManager ?? true;
  const sandboxConcurrency = normalizeForkSandboxConcurrency(options.sandboxConcurrency);
  const forkSamplePct = normalizeForkSamplePct(options.forkSamplePct);
  const runJobExclusive = options.runJobExclusive ?? (<T>(job: () => Promise<T>) => job());
  const artifacts = await initializeTreeSearchArtifacts({ outDir: run.outDir, preserveExisting: true });

  try {
    // Fork compatibility is validated against the identity the baseline
    // recorded in its manifest (task, runtime, best model, prompt, verifier).
    // Base-snapshot inputs (repo contents, upload excludes, cache keys) are
    // deliberately not re-derived: forks only restore recorded snapshots.
    const manifestResumeKey = await verifyForkCompatibleManifest(artifacts.runPath, run, options.bestModel);
    const resumeState = await loadSandboxTreeResumeState({
      artifacts,
      manager,
      expectedResumeKey: manifestResumeKey,
    });
    if (resumeState === undefined) {
      throw new Error("Fork collection requires an existing baseline run with readable artifacts in the output directory");
    }
    if (resumeState.decisions.some((decision) => decision.trajectoryId === "*" && decision.action === "retain_corrupt_trajectory")) {
      throw new Error(`Existing baseline artifacts are corrupt: ${resumeState.decisions.map((decision) => decision.reason).join("; ")}`);
    }

    const baselineExisting = resumeState.existing.get(BASELINE_PATH_ID);
    const baselineRecord = baselineExisting?.record;
    if (baselineExisting === undefined || baselineRecord === undefined) {
      throw new Error("Fork collection requires a completed baseline path row; run the baseline script first");
    }
    if (baselineExisting.corruptReason !== undefined) {
      throw new Error(`Baseline artifacts are corrupt: ${baselineExisting.corruptReason}`);
    }
    if (!isTerminalBaseline(baselineRecord)) {
      throw new Error(
        `Baseline is not complete (status ${baselineRecord.status}, no verifier outcome); finish the baseline before forking`,
      );
    }
    const runId = resumeState.runId ?? options.runId ?? defaultRunId("sandbox_forks");
    const resumeDecisions: TrajectoryResumeDecision[] = [];
    const resumePlans = new Map<string, TrajectoryResumePlan>();

    const baseline: RunTrajectoryResult = {
      record: baselineRecord,
      preTurnSnapshots: baselineExisting.steps.map((step) => ({ snapshotId: step.turn.parentSnapshotId, depth: step.turn.turnIndex })),
      steps: baselineExisting.steps,
      turnCount: baselineExisting.steps.length,
    };

    const trajectoryResults = new Map<string, RunTrajectoryResult>();
    trajectoryResults.set(BASELINE_PATH_ID, baseline);
    // Keep every previously recorded path (including forks from other model
    // sets) in the ledger; artifact writes rewrite whole files.
    for (const existing of resumeState.existing.values()) {
      if (existing.trajectoryId === BASELINE_PATH_ID || existing.record === undefined) continue;
      trajectoryResults.set(existing.trajectoryId, {
        record: existing.record,
        preTurnSnapshots: existing.steps.map((step) => ({ snapshotId: step.turn.parentSnapshotId, depth: step.turn.turnIndex })),
        steps: existing.steps,
        turnCount: existing.steps.length,
      });
    }

    const models = normalizeModels(options.bestModel, options.models);
    const candidates = nonBestModels(models, options.bestModel);
    const sampledTurnIndices =
      options.forkTurns === undefined
        ? sampledForkTurnIndices({
            task: run.task,
            message: run.message,
            preTurnSnapshots: baseline.preTurnSnapshots,
            samplePct: forkSamplePct,
          })
        : new Set(options.forkTurns.map((turn) => turn - 1).filter((turnIndex) => turnIndex >= 0 && turnIndex < baseline.preTurnSnapshots.length));
    const plans = buildForkPlans({
      preTurnSnapshots: baseline.preTurnSnapshots,
      sampledTurnIndices,
      models: candidates,
    });

    const forkRunOptions = plans.map(({ turnIndex, parent, model, trajectoryId }): RunTrajectoryOptions => {
      return {
        manager,
        runId,
        search: run,
        trajectoryId,
        policy: "suffix_owner",
        start: parent,
        modelForTurn: () => model,
        bestModel: options.bestModel,
        artifactsRoot: artifacts.artifactsRoot,
        substitutionTurnIndex: turnIndex,
        substitutionModel: model,
      };
    });

    const planForkResume = (runOptions: RunTrajectoryOptions): TrajectoryResumePlan => {
      const cached = resumePlans.get(runOptions.trajectoryId);
      if (cached !== undefined) return cached;
      const plan = planTrajectoryResume({
        resume: resumeState,
        trajectoryId: runOptions.trajectoryId,
        defaultStart: runOptions.start,
        maxTurns: run.maxTurns,
      });
      resumeDecisions.push(plan.decision);
      resumePlans.set(runOptions.trajectoryId, plan);
      return plan;
    };

    let reusedForkCount = 0;
    let executedForkCount = 0;
    const runForkWithResume = async (runOptions: RunTrajectoryOptions): Promise<RunTrajectoryResult> => {
      if (options.rerunCompleted === true) {
        const rerun = await runJobExclusive(async () => await runTrajectoryWithProgress(run, runOptions));
        executedForkCount += 1;
        return rerun;
      }
      const plan = planForkResume(runOptions);
      await emitResumeDecisionProgress(
        run,
        runOptions.policy,
        runOptions.substitutionModel ?? runOptions.bestModel,
        plan,
      );
      if (plan.reuse !== undefined) {
        reusedForkCount += 1;
        return plan.reuse;
      }
      if (plan.decision.action === "retain_corrupt_trajectory") return retainedCorruptTrajectoryResult(run, runOptions, plan);
      if (plan.start === undefined) throw new Error(`Fork ${runOptions.trajectoryId} cannot be resumed: ${plan.decision.reason}`);
      const rerun = await runJobExclusive(async () => await runTrajectoryWithProgress(run, { ...runOptions, start: plan.start! }));
      executedForkCount += 1;
      return combineTrajectoryResumeResult({
        previous: plan.existing,
        prefixSteps: plan.prefixSteps ?? [],
        rerun,
      });
    };

    const forkRun = await mapWithConcurrencySettled(forkRunOptions, sandboxConcurrency, runForkWithResume);
    for (const result of forkRun.results) {
      if (result === undefined) continue;
      trajectoryResults.set(result.record.trajectoryId, result);
    }

    const allResults = Array.from(trajectoryResults.values());
    const decisions = buildDecisionRecords({
      task: run.task,
      models,
      bestModel: options.bestModel,
      decisionTurns: decisionTurnsForResults(sampledTurnIndices, allResults),
      pathOutcomes: pathOutcomesForResults(allResults),
    });
    await writeTrajectoryArtifacts(artifacts, allResults);
    await writeDecisionArtifacts(artifacts, decisions);
    await writeResumeDecisions(artifacts, resumeDecisions);
    if (forkRun.firstError !== undefined) throw forkRun.firstError;

    await emitProgress(run, {
      phase: "completed",
      message: "fork collection completed",
      artifactDir: run.outDir,
    });
    return {
      runId,
      rootSnapshotId: resumeState.rootSnapshotId,
      turnsPath: artifacts.turnsPath,
      trajectoriesPath: artifacts.trajectoriesPath,
      decisionsPath: artifacts.decisionsPath,
      forkSamplePct,
      sampledTurnCount: sampledTurnIndices.size,
      plannedForkCount: plans.length,
      reusedForkCount,
      executedForkCount,
      modelCallCount: allResults.reduce((total, result) => total + result.record.modelCalls, 0),
      pathCount: allResults.length,
      decisionCount: decisions.length,
      usableDecisionCount: decisions.filter((decision) => decision.label.labelStatus === "usable").length,
    };
  } catch (error) {
    await emitProgress(run, {
      phase: "failed",
      message: `fork collection failed: ${shortErrorMessage(error)}`,
      artifactDir: run.outDir,
    });
    throw error;
  } finally {
    if (closeManager) await manager.close();
  }
}

function isTerminalBaseline(record: SandboxTrajectoryRecord): boolean {
  // Forks need an authoritative graded verifier outcome on the baseline; a
  // bare exit code (or a null one) is not proof either way.
  return typeof record.testsPassed === "boolean";
}

/**
 * Validates the baseline manifest identity against the fork inputs and returns
 * the manifest's own resume key for artifact loading. Each mismatch names the
 * differing input instead of failing on an opaque combined hash.
 */
async function verifyForkCompatibleManifest(
  runPath: string,
  run: { task: unknown; message: string; sandbox: unknown; testCommand: string; testFiles?: unknown },
  bestModel: unknown,
): Promise<string> {
  if (!existsSync(runPath)) throw new Error("Fork collection requires an existing baseline run (missing manifest.json); run the baseline script first");
  const manifest = JSON.parse(await readFile(runPath, "utf8")) as Record<string, unknown>;
  if (manifest.kind !== "run_manifest" || typeof manifest.resumeKey !== "string") {
    throw new Error("Baseline manifest.json is not a run_manifest with a resume key");
  }
  const mismatches: string[] = [];
  if (hashJson(manifest.task) !== hashJson(run.task)) mismatches.push("task");
  if (hashJson(manifest.runtime) !== hashJson(run.sandbox)) mismatches.push("runtime");
  if (hashJson(manifest.baselineModel) !== hashJson(bestModel)) mismatches.push("bestModel");
  const rootInputHash = hashJson({ task: run.task, message: run.message, instructions: DEFAULT_AGENT_INSTRUCTIONS });
  const manifestRoot = manifest.root as Record<string, unknown> | undefined;
  if (manifestRoot?.inputHash !== rootInputHash) mismatches.push("prompt/instructions");
  const verifierHash = hashJson({ command: run.testCommand, files: run.testFiles ?? [] });
  const manifestVerifier = manifest.verifier as Record<string, unknown> | undefined;
  if (manifestVerifier?.hash !== verifierHash) mismatches.push("verifier");
  if (mismatches.length > 0) {
    throw new Error(`Fork inputs do not match the baseline manifest: ${mismatches.join(", ")} differ`);
  }
  return manifest.resumeKey;
}

function decisionTurnsForResults(sampledTurnIndices: ReadonlySet<number>, results: RunTrajectoryResult[]): number[] {
  const turns = new Set<number>([...sampledTurnIndices].map((turnIndex) => turnIndex + 1));
  for (const result of results) {
    if (result.record.substitutionTurnIndex !== undefined) turns.add(result.record.substitutionTurnIndex + 1);
  }
  return [...turns];
}

function pathOutcomesForResults(results: RunTrajectoryResult[]): Map<string, SandboxDecisionPathOutcome> {
  return new Map(
    results.map((result) => [
      result.record.trajectoryId,
      {
        status: result.record.status,
        test:
          result.record.testsPassed === undefined && result.record.testExitCode === undefined
            ? undefined
            : { passed: result.record.testsPassed, exitCode: result.record.testExitCode },
      },
    ]),
  );
}
