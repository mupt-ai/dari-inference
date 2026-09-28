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
    while (current.depth < options.run.maxTurns) {
      preTurnSnapshots.push(current);
      const turnResult = await runTrajectoryTurn({
        manager: options.manager,
        run: options.run,
        runId: options.runId,
        trajectoryId: options.trajectoryId,
        policy: options.policy,
        current,
        modelForTurn: options.modelForTurn,
        artifactsRoot: options.artifactsRoot,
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
      await terminateQuietly(liveSandbox, sandboxCleanupTimeoutMs(options.run.sandboxOperationTimeoutMs));
      liveSandbox = undefined;
    }
  }

  const finalization = await finalizeTrajectory({
    manager: options.manager,
    run: options.run,
    trajectoryId: options.trajectoryId,
    policy: options.policy,
    snapshotId: current.snapshotId,
    artifactsRoot: options.artifactsRoot,
    canRunTests,
    testSkipReason,
    finalMessage: finalAssistantText(steps),
  });
  if (finalization.status !== undefined) status = finalization.status;

  return {
    record: {
      schemaVersion: 1,
      kind: "sandbox_trajectory",
      runId: options.runId,
      task: options.run.task,
      trajectoryId: options.trajectoryId,
      policy: options.policy,
      status,
      startSnapshotId: options.start.snapshotId,
      finalSnapshotId: current.snapshotId,
      turns,
      modelCalls,
      testsPassed: finalization.test?.passed,
      testScore: finalization.test?.score,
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

function finalAssistantText(steps: readonly TrajectoryStep[]): string | undefined {
  const message = steps.at(-1)?.assistantMessage;
  if (message?.role !== "assistant") return undefined;
  const text = message.content
    .flatMap((content) => content.type === "text" ? [content.text] : [])
    .join("\n")
    .trim();
  return text === "" ? undefined : text;
}
