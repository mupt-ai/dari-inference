import { resolve } from "node:path";
import { isMainModule } from "./main-module.js";
import { assertKnownFlags, booleanFlag, numberFlag, parseCli, stringValueFlag, type Flags } from "./args.js";
import { ModalSandboxManager } from "../modal/ModalSandboxManager.js";
import { DEFAULT_MODAL_APP } from "../modal/defaults.js";
import {
  DEFAULT_SANDBOX_OPERATION_TIMEOUT_MS,
  DEFAULT_SANDBOX_SESSION_TIMEOUT_MS,
} from "../sandbox/defaults.js";
import { normalizeTimeoutMs, sandboxCleanupTimeoutMs } from "../sandbox/timeouts.js";
import {
  runSnapshotTask,
  type SnapshotRunSandboxManager,
  type SandboxStartState,
  type SnapshotRunStep,
} from "../sandbox/snapshotRun.js";
import { defaultRunId } from "../utils/ids.js";
import { sandboxProviderForFlags, ttlFlag, type SandboxProvider } from "./sandbox-flags.js";

const RUN_SNAPSHOT_TASK_FLAGS = [
  "image",
  "from-snapshot",
  "setup",
  "step",
  "workdir",
  "out-dir",
  "run-id",
  "keep-sandbox-open",
  "no-step-snapshots",
  "sandbox-provider",
  "step-timeout-ms",
  "operation-timeout-ms",
  "modal-app",
  "modal-environment",
  "modal-timeout-ms",
  "modal-idle-timeout-ms",
  "snapshot-ttl-ms",
] as const;

export const DEFAULT_SNAPSHOT_RUN_WORKDIR = "/root";

export interface SnapshotTaskPlan {
  startState: SandboxStartState;
  steps: SnapshotRunStep[];
  workdir: string;
  outDir: string;
  runId: string;
  keepSandboxOpen: boolean;
  snapshotEveryStep: boolean;
  sandboxProvider: SandboxProvider;
  stepTimeoutMs: number | undefined;
  operationTimeoutMs: number;
}

export function snapshotTaskPlan(flags: Flags): SnapshotTaskPlan {
  assertKnownFlags(flags, RUN_SNAPSHOT_TASK_FLAGS, "run:snapshot-task");
  const image = stringValueFlag(flags, "image");
  const fromSnapshot = stringValueFlag(flags, "from-snapshot");
  if ((image === undefined) === (fromSnapshot === undefined)) {
    throw new Error("Provide exactly one start state: --image <docker image / provider image id> or --from-snapshot <snapshot id>");
  }
  const setupCommands = stringListValues(flags, "setup");
  const stepCommands = stringListValues(flags, "step");
  if (stepCommands.length === 0) throw new Error("Provide at least one --step <shell command>");
  const steps: SnapshotRunStep[] = [
    ...setupCommands.map((command, index): SnapshotRunStep => ({ name: `setup-${index + 1}`, command })),
    ...stepCommands.map((command, index): SnapshotRunStep => ({ name: `step-${index + 1}`, command })),
  ];
  const provider = sandboxProviderForFlags(flags);
  const runId = stringValueFlag(flags, "run-id") ?? defaultRunId("snapshot_run");
  const operationTimeoutMs = normalizeTimeoutMs(
    numberFlag(flags, "operation-timeout-ms") ?? DEFAULT_SANDBOX_OPERATION_TIMEOUT_MS,
    "operation-timeout-ms",
  );
  // Steps default to the operation timeout so a hung command cannot stall
  // the run forever.
  const stepTimeoutMs = normalizeTimeoutMs(numberFlag(flags, "step-timeout-ms"), "step-timeout-ms") ?? operationTimeoutMs;
  if (stepTimeoutMs > operationTimeoutMs) {
    throw new Error("--step-timeout-ms must not exceed --operation-timeout-ms; raise --operation-timeout-ms to allow longer steps");
  }
  return {
    startState: fromSnapshot === undefined ? { kind: "base_environment", image } : { kind: "snapshot", snapshotId: fromSnapshot },
    steps,
    workdir: stringValueFlag(flags, "workdir") ?? DEFAULT_SNAPSHOT_RUN_WORKDIR,
    outDir: resolve(stringValueFlag(flags, "out-dir") ?? `runs/${runId}`),
    runId,
    keepSandboxOpen: booleanFlag(flags, "keep-sandbox-open"),
    snapshotEveryStep: !booleanFlag(flags, "no-step-snapshots"),
    sandboxProvider: provider,
    stepTimeoutMs,
    operationTimeoutMs,
  };
}

function stringListValues(flags: Flags, name: string): string[] {
  const value = flags[name];
  if (value === undefined) return [];
  const rawValues = Array.isArray(value) ? value : [value];
  return rawValues.map((raw) => {
    if (typeof raw !== "string" || raw.length === 0) throw new Error(`--${name} requires a shell command value`);
    return raw;
  });
}

function managerForPlan(plan: SnapshotTaskPlan, flags: Flags): { manager: SnapshotRunSandboxManager; close: () => Promise<void> } {
  const image = plan.startState.kind === "base_environment" ? plan.startState.image : undefined;
  const modal = new ModalSandboxManager(
    {
      appName: stringValueFlag(flags, "modal-app") ?? DEFAULT_MODAL_APP,
      baseImage: image ?? "unused-snapshot-start-state",
      environment: stringValueFlag(flags, "modal-environment"),
      timeoutMs: numberFlag(flags, "modal-timeout-ms") ?? DEFAULT_SANDBOX_SESSION_TIMEOUT_MS,
      idleTimeoutMs: numberFlag(flags, "modal-idle-timeout-ms"),
      workdir: plan.workdir,
      snapshotTtlMs: ttlFlag(flags, "snapshot-ttl-ms") ?? null,
    },
    { operationTimeoutMs: plan.operationTimeoutMs },
  );
  return { manager: modal, close: () => modal.close() };
}

async function main(): Promise<void> {
  const parsed = parseCli(["run-snapshot-task", ...process.argv.slice(2)]);
  const plan = snapshotTaskPlan(parsed.flags);
  const { manager, close } = managerForPlan(plan, parsed.flags);
  try {
    const result = await runSnapshotTask({
      manager,
      startState: plan.startState,
      steps: plan.steps,
      workdir: plan.workdir,
      outDir: plan.outDir,
      runId: plan.runId,
      keepSandboxOpen: plan.keepSandboxOpen,
      snapshotEveryStep: plan.snapshotEveryStep,
      stepTimeoutMs: plan.stepTimeoutMs,
      cleanupTimeoutMs: sandboxCleanupTimeoutMs(plan.operationTimeoutMs),
      onProgress: (event) => {
        process.stderr.write(`[snapshot-run] ${event.phase}: ${event.message}\n`);
      },
    });
    process.stdout.write(`${JSON.stringify(result, null, 2)}\n`);
    if (result.keptOpen) {
      process.stderr.write(
        `[snapshot-run] sandbox left open for inspection: id=${result.sandboxId ?? "unknown"} provider=${plan.sandboxProvider} (details in ${result.sandboxInfoPath})\n`,
      );
    }
    if (result.status === "failed") process.exitCode = 1;
  } finally {
    // Closing the manager releases the local client only; a kept-open sandbox
    // keeps running on the provider until its session timeout.
    await close();
  }
}

if (isMainModule(import.meta.url)) {
  main().catch((error) => {
    console.error(error instanceof Error ? error.stack || error.message : String(error));
    process.exit(1);
  });
}
