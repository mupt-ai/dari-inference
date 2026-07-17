import { DEFAULT_AGENT_INSTRUCTIONS } from "./defaults.js";
import { defaultRunId } from "../utils/ids.js";
import type { SandboxBaselineOptions, SandboxBaselineResult } from "./types.js";
import type { RunTrajectoryOptions, RunTrajectoryResult } from "./trajectoryTypes.js";
import { createRootNodeState } from "./nodeState.js";
import { emitProgress, shortErrorMessage } from "./progress.js";
import { resolveRootSnapshot } from "./rootSnapshot.js";
import {
  initializeTreeSearchArtifacts,
  resetTrajectoryOutputFiles,
  writeTrajectoryArtifacts,
} from "./treeArtifacts.js";
import { refreshDecisionLabelsForPaths } from "./decisionsRefresh.js";
import { hasBaseSnapshotFailureProgress } from "../sandbox/runtime.js";
import {
  combineTrajectoryResumeResult,
  loadSandboxTreeResumeState,
  planTrajectoryResume,
  type TrajectoryResumeDecision,
} from "./trajectoryResume.js";
import {
  computeRunKeys,
  emitResumeDecisionProgress,
  normalizeRunOptions,
  retainedCorruptTrajectoryResult,
  runTrajectoryWithProgress,
  writeResumeDecisions,
  writeRunMetadata,
  type SandboxCollectRuntime,
} from "./collectShared.js";

export const BASELINE_PATH_ID = "baseline";

/**
 * Runs the baseline trajectory for one task: best model on every turn inside a
 * persistent sandbox, snapshotting after each completed agent turn, verifier
 * from the final snapshot. Writes the compact result/ contract and exits; fork
 * rollouts are a separate script (collectSandboxForks).
 */
export async function collectSandboxBaseline(options: SandboxBaselineOptions, runtime: SandboxCollectRuntime): Promise<SandboxBaselineResult> {
  const run = normalizeRunOptions(options);
  const requestedRunId = options.runId ?? defaultRunId("sandbox_baseline");
  const manager = runtime.manager;
  const closeManager = runtime.closeManager ?? true;
  const keys = computeRunKeys(run, options.bestModel);
  const artifacts = await initializeTreeSearchArtifacts({
    outDir: run.outDir,
    preserveExisting: run.resumeFromExisting,
  });
  const rootState = createRootNodeState({ task: run.task, message: run.message, instructions: DEFAULT_AGENT_INSTRUCTIONS });

  try {
    const resumeState = run.resumeFromExisting
      ? await loadSandboxTreeResumeState({
          artifacts,
          manager,
          expectedResumeKey: keys.resumeKey,
        })
      : undefined;
    if (run.resumeFromExisting && resumeState === undefined) {
      throw new Error(
        "Existing trajectory artifacts cannot be resumed because their manifest is missing, unreadable, or does not match the current inputs; use --rerun-completed to start fresh",
      );
    }
    if (resumeState !== undefined && !resumeState.existing.has(BASELINE_PATH_ID) && resumeState.existing.size > 0) {
      // Fork/branch rows exist but the baseline row is unreadable; rebuilding a
      // fresh baseline here would rewrite the ledgers without those branches.
      throw new Error(
        "Existing artifacts contain fork paths but no readable baseline; refusing to rebuild the baseline over them (use --rerun-completed to regenerate the whole task)",
      );
    }
    const runId = resumeState?.runId ?? requestedRunId;
    const resumeDecisions: TrajectoryResumeDecision[] = [...(resumeState?.decisions ?? [])];

    if (resumeState?.decisions.some((decision) => decision.trajectoryId === "*" && decision.action === "retain_corrupt_trajectory")) {
      await writeResumeDecisions(artifacts, resumeDecisions);
      throw new Error(`Existing trajectory resume state is corrupt: ${resumeState.decisions.map((decision) => decision.reason).join("; ")}`);
    }

    if (resumeState === undefined) {
      await writeRunMetadata({
        run,
        artifacts,
        runId,
        bestModel: options.bestModel,
        keys,
        sandboxOperationTimeoutMs: run.sandboxOperationTimeoutMs!,
      });
    }

    const { rootSnapshotId, cacheResult } =
      resumeState === undefined
        ? await resolveRootSnapshot({
            search: run,
            manager,
            rootState,
            uploadExcludes: keys.uploadExcludes,
            artifacts,
            runId,
          })
        : {
            rootSnapshotId: resumeState.rootSnapshotId,
            cacheResult: {
              status: "disabled" as const,
              rootSnapshotId: resumeState.rootSnapshotId,
            },
          };
    if (resumeState !== undefined) {
      await emitProgress(run, {
        phase: "creating_base_snapshot",
        message: `reusing existing root snapshot ${resumeState.rootSnapshotId} for baseline resume`,
        artifactDir: run.outDir,
        setupProgressPath: artifacts.baseSnapshotProgressPath,
      });
    }
    if (!run.resumeFromExisting) await resetTrajectoryOutputFiles(artifacts);

    const runOptions: RunTrajectoryOptions = {
      manager,
      runId,
      search: run,
      trajectoryId: BASELINE_PATH_ID,
      policy: "baseline",
      start: { snapshotId: rootSnapshotId, depth: 0 },
      modelForTurn: () => options.bestModel,
      bestModel: options.bestModel,
      artifactsRoot: artifacts.artifactsRoot,
    };
    const plan = planTrajectoryResume({
      resume: resumeState,
      trajectoryId: BASELINE_PATH_ID,
      defaultStart: runOptions.start,
      maxTurns: run.maxTurns,
    });
    resumeDecisions.push(plan.decision);
    await emitResumeDecisionProgress(run, runOptions.policy, options.bestModel, plan);

    let baseline: RunTrajectoryResult;
    if (plan.reuse !== undefined) {
      baseline = plan.reuse;
    } else if (plan.decision.action === "retain_corrupt_trajectory") {
      baseline = retainedCorruptTrajectoryResult(run, runOptions, plan);
    } else if (plan.start === undefined) {
      throw new Error(`Baseline cannot be resumed: ${plan.decision.reason}`);
    } else {
      const rerun = await runTrajectoryWithProgress(run, { ...runOptions, start: plan.start });
      baseline = combineTrajectoryResumeResult({
        previous: plan.existing,
        prefixSteps: plan.prefixSteps ?? [],
        rerun,
      });
    }

    // Fork paths recorded by a previous fork run stay in the ledgers so a
    // baseline re-invocation over an already-forked run does not orphan them.
    const corruptForks =
      resumeState === undefined
        ? []
        : [...resumeState.existing.values()].filter(
            (existing) => existing.trajectoryId !== BASELINE_PATH_ID && existing.corruptReason !== undefined,
          );
    if (corruptForks.length > 0) {
      // Rewriting ledgers from partial steps would keep these forks' path rows
      // while silently dropping their turn rows and contexts.
      throw new Error(
        `Existing fork paths cannot be reloaded (${corruptForks
          .map((existing) => `${existing.trajectoryId}: ${existing.corruptReason}`)
          .join("; ")}); refusing to rewrite ledgers over them`,
      );
    }
    const otherResults =
      resumeState === undefined
        ? []
        : [...resumeState.existing.values()]
            .filter((existing) => existing.trajectoryId !== BASELINE_PATH_ID && existing.record !== undefined)
            .map((existing) => ({
              record: existing.record!,
              preTurnSnapshots: existing.steps.map((step) => ({ snapshotId: step.turn.parentSnapshotId, depth: step.turn.turnIndex })),
              steps: existing.steps,
              turnCount: existing.steps.length,
            }));
    const trajectoryResults = [baseline, ...otherResults];
    // A baseline repair can change the baseline verifier outcome. Parse and
    // compute existing decision labels before replacing the trajectory
    // ledgers, so an unreadable decisions file cannot leave stale labels next
    // to new path outcomes.
    const refreshed = await refreshDecisionLabelsForPaths({
      resultDir: run.outDir,
      paths: trajectoryResults.map((result) => ({
        pathId: result.record.trajectoryId,
        status: result.record.status,
        test:
          result.record.testsPassed === undefined && result.record.testExitCode === undefined
            ? undefined
            : { passed: result.record.testsPassed, exitCode: result.record.testExitCode },
      })),
      beforeWrite: () => writeTrajectoryArtifacts(artifacts, trajectoryResults),
    });
    if (!refreshed.refreshed) {
      if (refreshed.reason === "decisions_file_missing") {
        await writeTrajectoryArtifacts(artifacts, trajectoryResults);
      } else {
        throw new Error(`Cannot update baseline artifacts because decision labels were not refreshed: ${refreshed.reason ?? "unknown reason"}`);
      }
    }
    if (resumeState !== undefined) {
      await writeRunMetadata({
        run,
        artifacts,
        runId,
        bestModel: options.bestModel,
        keys,
        sandboxOperationTimeoutMs: run.sandboxOperationTimeoutMs!,
      });
    }
    if (run.resumeFromExisting) await writeResumeDecisions(artifacts, resumeDecisions);

    await emitProgress(run, {
      phase: "completed",
      message: "baseline collection completed",
      artifactDir: run.outDir,
    });
    return {
      runId,
      rootSnapshotId,
      rootSnapshotCache: cacheResult,
      turnsPath: artifacts.turnsPath,
      trajectoriesPath: artifacts.trajectoriesPath,
      baseSnapshotProgressPath: artifacts.baseSnapshotProgressPath,
      status: baseline.record.status,
      testsPassed: baseline.record.testsPassed,
      turnCount: baseline.turnCount,
      modelCallCount: baseline.record.modelCalls,
    };
  } catch (error) {
    if (!hasBaseSnapshotFailureProgress(error)) {
      await emitProgress(run, {
        phase: "failed",
        message: `baseline collection failed: ${shortErrorMessage(error)}`,
        artifactDir: run.outDir,
      });
    }
    throw error;
  } finally {
    if (closeManager) await manager.close();
  }
}
