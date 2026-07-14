import type { SandboxTrajectoryStatus } from "./types.js";
import type { RunTrajectoryOptions, RunTrajectoryResult, SnapshotRef, TrajectoryStep } from "./trajectoryTypes.js";
import type { SandboxHandle } from "../sandbox/runtime.js";
import { elapsedMs } from "../utils/time.js";
import { runTrajectoryTurn } from "./trajectoryTurn.js";
import { finalizeTrajectory } from "./trajectoryFinalize.js";
import { terminateQuietly } from "../sandbox/sandboxOps.js";
import { sandboxCleanupTimeoutMs } from "../sandbox/timeouts.js";

export { readState, writeState } from "./nodeState.js";
export { terminateQuietly } from "../sandbox/sandboxOps.js";

export async function runTrajectory(options: RunTrajectoryOptions): Promise<RunTrajectoryResult> {
  const started = process.hrtime.bigint();
  let current = options.start;
  const preTurnSnapshots: SnapshotRef[] = [];
  const steps: TrajectoryStep[] = [];
  let status: SandboxTrajectoryStatus = "max_turns";
  let turns = 0;
  let modelCalls = 0;
  let canRunTests = true;
  let testSkipReason: string | undefined;
  let firstTurnModelCallStatus: RunTrajectoryResult["firstTurnModelCallStatus"];
  // One live sandbox is reused across the whole trajectory; each completed turn
  // snapshots its state, and any turn retry recreates the sandbox from the
  // pre-turn snapshot instead of trusting a half-mutated live one.
  let liveSandbox: SandboxHandle | undefined;
  try {
    while (current.depth < options.search.maxTurns) {
      preTurnSnapshots.push(current);
      const model = options.modelForTurn(current.depth);
      const turnResult = await runTrajectoryTurn({
        manager: options.manager,
        search: options.search,
        runId: options.runId,
        trajectoryId: options.trajectoryId,
        policy: options.policy,
        current,
        model,
        artifactsRoot: options.artifactsRoot,
        substitutionTurnIndex: options.substitutionTurnIndex,
        substitutionModel: options.substitutionModel,
        liveSandbox,
      });
      liveSandbox = turnResult.liveSandbox;
      modelCalls += turnResult.modelCallAttempts ?? (turnResult.step === undefined ? 0 : 1);
      if (turns === 0 && turnResult.modelCallStatus !== undefined) firstTurnModelCallStatus = turnResult.modelCallStatus;

      if (turnResult.step !== undefined) {
        steps.push(turnResult.step);
        turns += 1;
      }
      current = turnResult.current;

      if (turnResult.status !== undefined) {
        status = turnResult.status;
        canRunTests = turnResult.testable;
        testSkipReason = turnResult.testSkipReason;
        break;
      }
    }
  } finally {
    if (liveSandbox !== undefined) {
      await terminateQuietly(liveSandbox, sandboxCleanupTimeoutMs(options.search.sandboxOperationTimeoutMs));
      liveSandbox = undefined;
    }
  }

  const finalization = await finalizeTrajectory({
    manager: options.manager,
    search: options.search,
    trajectoryId: options.trajectoryId,
    policy: options.policy,
    snapshotId: current.snapshotId,
    artifactsRoot: options.artifactsRoot,
    canRunTests,
    testSkipReason,
  });
  if (finalization.status !== undefined) status = finalization.status;

  return {
    record: {
      schemaVersion: 1,
      kind: "sandbox_trajectory",
      runId: options.runId,
      task: options.search.task,
      trajectoryId: options.trajectoryId,
      policy: options.policy,
      status,
      startSnapshotId: options.start.snapshotId,
      finalSnapshotId: current.snapshotId,
      turns,
      modelCalls,
      bestModel: options.bestModel,
      substitutionTurnIndex: options.substitutionTurnIndex,
      substitutionModel: options.substitutionModel,
      testsPassed: finalization.test?.passed,
      testExitCode: finalization.test?.exitCode,
      testArtifactDir: finalization.testArtifactDir,
      durationMs: elapsedMs(started),
    },
    preTurnSnapshots,
    steps,
    turnCount: turns,
    firstTurnModelCallStatus,
  };
}
