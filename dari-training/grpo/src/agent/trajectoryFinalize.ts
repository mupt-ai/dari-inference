import { mkdir, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { dirname as sandboxDirname, isAbsolute as isAbsoluteSandboxPath, normalize as normalizeSandboxPath } from "node:path/posix";
import { serializeError } from "../utils/errors.js";
import { elapsedMs } from "../utils/time.js";
import { TimeoutError, withTimeout } from "../utils/concurrency.js";
import type { SandboxHandle } from "../sandbox/runtime.js";
import type { SandboxPolicy, SandboxTestFile, SandboxTestResult, SandboxRunOptions } from "./types.js";
import type { TrajectorySandboxManager } from "./trajectoryTypes.js";
import { writeJson } from "../storage/json.js";
import { emitProgress } from "./progress.js";
import { terminateQuietly } from "../sandbox/sandboxOps.js";
import { sandboxCleanupTimeoutMs } from "../sandbox/timeouts.js";
import { DEFAULT_SANDBOX_INFRASTRUCTURE_RETRY_ATTEMPTS } from "../sandbox/defaults.js";
import { NODE_STATE_DIR } from "./defaults.js";
import {
  createSandboxInfrastructureRetryEvent,
  isRetryableSandboxInfrastructureError,
  sandboxInfrastructureRetryDelayMs,
  sleepSandboxInfrastructureRetry,
  type SandboxInfrastructureRetryEvent,
} from "../sandbox/infraRetry.js";

export interface TrajectoryFinalizationResult {
  testArtifactDir: string;
  test?: SandboxTestResult | undefined;
  status?: "test_error" | undefined;
}

export async function finalizeTrajectory(options: {
  manager: TrajectorySandboxManager;
  run: SandboxRunOptions;
  trajectoryId: string;
  policy: SandboxPolicy;
  snapshotId: string;
  artifactsRoot: string;
  canRunTests: boolean;
  testSkipReason?: string | undefined;
  finalMessage?: string | undefined;
}): Promise<TrajectoryFinalizationResult> {
  const testArtifactDir = join(options.artifactsRoot, options.trajectoryId, "test");
  let test: SandboxTestResult | undefined;
  let status: "test_error" | undefined;
  const retryEvents: SandboxInfrastructureRetryEvent[] = [];
  try {
    await mkdir(testArtifactDir, { recursive: true });
    if (options.canRunTests) {
      await emitProgress(options.run, {
        phase: "running_test",
        message: `running verifier/test command for ${options.trajectoryId}`,
        trajectoryId: options.trajectoryId,
        policy: options.policy,
        testArtifactDir,
        testCommand: options.run.testCommand,
      });
      test = await runTest(options.manager, options.snapshotId, options.run, options.finalMessage, retryEvents);
      if (options.run.gradeTest !== undefined) {
        await writeJson(join(testArtifactDir, "grade.json"), {
          schemaVersion: 1,
          kind: "sandbox_test_grade",
          exitCodePassed: test.exitCode === 0,
          gradedPassed: test.passed,
        });
      }
      if (retryEvents.length > 0) await writeJson(join(testArtifactDir, "infra_retries.json"), retryEvents);
      await writeJson(join(testArtifactDir, "result.json"), test);
      await writeFile(join(testArtifactDir, "stdout.txt"), test.stdout, "utf8");
      await writeFile(join(testArtifactDir, "stderr.txt"), test.stderr, "utf8");
    } else {
      await emitProgress(options.run, {
        phase: "running_test",
        message: `skipping verifier/test command for ${options.trajectoryId}: ${options.testSkipReason ?? "trajectory is not testable"}`,
        trajectoryId: options.trajectoryId,
        policy: options.policy,
        testArtifactDir,
      });
      await writeJson(join(testArtifactDir, "skipped.json"), { reason: options.testSkipReason ?? "trajectory is not testable" });
    }
  } catch (error) {
    if (options.canRunTests) status = "test_error";
    // Never keep an ungraded exit-code outcome when grading (or the test run)
    // failed part-way; test_error rows stay unresolved for repair reruns.
    test = undefined;
    if (retryEvents.length > 0) await writeJson(join(testArtifactDir, "infra_retries.json"), retryEvents);
    await writeJson(join(testArtifactDir, "failure.json"), serializeError(error));
  }

  return { testArtifactDir, test, status };
}

async function runTest(
  manager: TrajectorySandboxManager,
  snapshotId: string,
  run: SandboxRunOptions,
  finalMessage: string | undefined,
  retryEvents: SandboxInfrastructureRetryEvent[],
): Promise<SandboxTestResult> {
  const operationTimeoutMs = run.sandboxOperationTimeoutMs;
  let lastError: unknown;
  for (let attempt = 1; attempt <= DEFAULT_SANDBOX_INFRASTRUCTURE_RETRY_ATTEMPTS; attempt += 1) {
    try {
      if (run.verify !== undefined) return await run.verify({ manager, snapshotId, operationTimeoutMs, finalMessage });
      if (run.testCommand === undefined) throw new Error("Sandbox run has neither a verifier nor a test command");
      const test = await runTestAttempt(
        manager,
        snapshotId,
        run.testCommand,
        run.sandbox.workdir,
        run.testFiles ?? [],
        run.testTimeoutMs,
        operationTimeoutMs,
      );
      if (run.gradeTest === undefined) return test;
      return { ...test, passed: await run.gradeTest(test) };
    } catch (error) {
      lastError = error;
      const retrying = attempt < DEFAULT_SANDBOX_INFRASTRUCTURE_RETRY_ATTEMPTS && isRetryableTestInfrastructureError(error);
      const delayMs = retrying ? sandboxInfrastructureRetryDelayMs(attempt) : undefined;
      retryEvents.push(
        createSandboxInfrastructureRetryEvent({
          operation: "sandbox_test",
          attempt,
          maxAttempts: DEFAULT_SANDBOX_INFRASTRUCTURE_RETRY_ATTEMPTS,
          retrying,
          delayMs,
          error,
        }),
      );
      if (!retrying) break;
      await sleepSandboxInfrastructureRetry(delayMs ?? 0);
    }
  }
  throw lastError;
}

async function runTestAttempt(
  manager: TrajectorySandboxManager,
  snapshotId: string,
  command: string,
  workdir: string,
  testFiles: SandboxTestFile[],
  timeoutMs: number | undefined,
  operationTimeoutMs: number | undefined,
): Promise<SandboxTestResult> {
  const started = process.hrtime.bigint();
  let sandbox: SandboxHandle | undefined;
  try {
    sandbox = await withTimeout(
      manager.createSandboxFromSnapshot(snapshotId),
      operationTimeoutMs,
      `Sandbox test environment creation timed out for snapshot ${snapshotId}`,
      { snapshotId },
    );
    for (const file of testFiles) {
      await prepareTestFile(sandbox, file, workdir, snapshotId, operationTimeoutMs);
    }
    const execParams = {
      mode: "text" as const,
      workdir,
      ...(timeoutMs === undefined ? {} : { timeoutMs }),
    };
    const process = await withTimeout(
      sandbox.exec(["bash", "-lc", testCommandFileOutputScript(command, timeoutMs)], execParams),
      operationTimeoutMs,
      "Sandbox test command start timed out",
      {
        snapshotId,
      },
    );
    // The wait must honor the full test budget: verifiers (e.g. Harbor's
    // official test.sh) legitimately run far past the infra operation timeout,
    // which only bounds start/read/upload steps.
    const waitTimeoutMs = timeoutMs === undefined ? undefined : timeoutMs + 30_000;
    await withTimeout(process.wait(), waitTimeoutMs ?? operationTimeoutMs, "Sandbox test command wrapper timed out", {
      snapshotId,
    });
    const [stdout, stderr, exitCodeText] = await withTimeout(
      Promise.all([
        sandbox.filesystem.readText(TEST_STDOUT_REMOTE_PATH),
        sandbox.filesystem.readText(TEST_STDERR_REMOTE_PATH),
        sandbox.filesystem.readText(TEST_EXIT_REMOTE_PATH),
      ]),
      operationTimeoutMs,
      "Sandbox test command output read timed out",
      { snapshotId },
    );
    const exitCode = Number.parseInt(exitCodeText.trim(), 10);
    if (!Number.isInteger(exitCode)) throw new Error(`Sandbox test command did not write a numeric exit code: ${JSON.stringify(exitCodeText)}`);
    return { passed: exitCode === 0, exitCode, stdout, stderr, durationMs: elapsedMs(started) };
  } finally {
    if (sandbox !== undefined) await terminateQuietly(sandbox, sandboxCleanupTimeoutMs(operationTimeoutMs));
  }
}

const TEST_STDOUT_REMOTE_PATH = "/tmp/dari-training-trajectory-test.stdout";
const TEST_STDERR_REMOTE_PATH = "/tmp/dari-training-trajectory-test.stderr";
const TEST_EXIT_REMOTE_PATH = "/tmp/dari-training-trajectory-test.exit";

function testCommandFileOutputScript(command: string, timeoutMs: number | undefined): string {
  const timeoutSeconds = timeoutMs === undefined ? undefined : Math.max(1, Math.floor(timeoutMs / 1000) - 5);
  return [
    "set -u",
    `stdout=${shellQuote(TEST_STDOUT_REMOTE_PATH)}`,
    `stderr=${shellQuote(TEST_STDERR_REMOTE_PATH)}`,
    `exit_file=${shellQuote(TEST_EXIT_REMOTE_PATH)}`,
    `user_command=${shellQuote(command)}`,
    'rm -f -- "$stdout" "$stderr" "$exit_file"',
    timeoutSeconds === undefined
      ? 'bash -lc "$user_command" >"$stdout" 2>"$stderr"'
      : `timeout ${timeoutSeconds}s bash -lc "$user_command" >"$stdout" 2>"$stderr"`,
    'code=$?',
    'printf "%s\\n" "$code" >"$exit_file"',
    "exit 0",
  ].join("\n");
}

async function prepareTestFile(
  sandbox: SandboxHandle,
  file: SandboxTestFile,
  workdir: string,
  snapshotId: string,
  operationTimeoutMs: number | undefined,
): Promise<void> {
  const path = validateSandboxTestFilePath(file.path, workdir);
  await withTimeout(
    removeExistingTestFile(sandbox, path),
    operationTimeoutMs,
    `Sandbox test file cleanup timed out for ${path}`,
    { snapshotId },
  );
  await withTimeout(
    sandbox.filesystem.makeDirectory(sandboxDirname(path), { createParents: true }),
    operationTimeoutMs,
    `Sandbox test file parent creation timed out for ${path}`,
    { snapshotId },
  );
  await withTimeout(sandbox.filesystem.writeText(file.content, path), operationTimeoutMs, `Sandbox test file write timed out for ${path}`, {
    snapshotId,
  });
  const written = await withTimeout(sandbox.filesystem.readText(path), operationTimeoutMs, `Sandbox test file verify timed out for ${path}`, {
    snapshotId,
  });
  if (written !== file.content) throw new Error(`Sandbox test file verification failed for ${path}`);
}

function validateSandboxTestFilePath(path: string, workdir: string): string {
  if (path.length === 0 || path.includes("\0")) throw new Error("Sandbox test file path must be a non-empty absolute sandbox path");
  if (!isAbsoluteSandboxPath(path)) throw new Error(`Sandbox test file path must be absolute: ${path}`);
  if (path.endsWith("/")) throw new Error(`Sandbox test file path must name a file, not a directory: ${path}`);
  const normalizedPath = normalizeSandboxPath(path);
  if (normalizedPath === "/") throw new Error("Sandbox test file path must not be /");
  if (normalizedPath === normalizeSandboxPath(workdir)) throw new Error(`Sandbox test file path must not be the sandbox workdir: ${path}`);
  if (isSameOrInsideSandboxPath(normalizedPath, normalizeSandboxPath(NODE_STATE_DIR))) {
    throw new Error(`Sandbox test file path must not be inside ${NODE_STATE_DIR}: ${path}`);
  }
  return normalizedPath;
}

function isSameOrInsideSandboxPath(path: string, directory: string): boolean {
  return path === directory || path.startsWith(`${directory}/`);
}

async function removeExistingTestFile(sandbox: SandboxHandle, path: string): Promise<void> {
  const quotedPath = shellQuote(path);
  const process = await sandbox.exec(
    [
      "bash",
      "-lc",
      `set -eu
path=${quotedPath}
if [ -e "$path" ] && [ ! -f "$path" ] && [ ! -L "$path" ]; then
  printf 'Sandbox test file path exists and is not a regular file or symlink: %s\n' "$path" >&2
  exit 40
fi
rm -f -- "$path"`,
    ],
    { mode: "text" },
  );
  const [stderr, exitCode] = await Promise.all([process.stderr.readText(), process.wait()]);
  if (exitCode !== 0) {
    const detail = stderr.trim();
    throw new Error(`Sandbox test file cleanup failed for ${path}${detail.length === 0 ? "" : `: ${detail}`}`);
  }
}

function shellQuote(value: string): string {
  return `'${value.replace(/'/g, `'"'"'`)}'`;
}

function isRetryableTestInfrastructureError(error: unknown): boolean {
  if (
    error instanceof Error &&
    /Official SWE-bench grader found no test output.*missing_test_output_markers/i.test(
      error.message,
    )
  ) {
    return true;
  }
  if (!isRetryableSandboxInfrastructureError(error)) return false;
  if (error instanceof TimeoutError && /(Sandbox test|Harbor verifier) command timed out/i.test(error.message)) return false;
  return true;
}
