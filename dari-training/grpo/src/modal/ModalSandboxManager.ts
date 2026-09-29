import { mkdtemp, rm } from "node:fs/promises";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { ModalClient, type App, type Image, type Sandbox, type SandboxCreateParams } from "modal";
import type { ModalSandboxConfig } from "./types.js";
import { markBaseSnapshotFailureProgress } from "../sandbox/runtime.js";
import type {
  BaseSnapshotProgressEvent,
  BaseSnapshotProgressEventType,
  BaseSnapshotProgressOptions,
  BaseSnapshotProgressPhase,
  CreateBaseSnapshotOptions,
  SandboxHandle,
  TrajectoryRunManager,
} from "../sandbox/runtime.js";
import { modalCleanupTimeoutMs } from "./timeouts.js";
import { runCommand } from "../utils/process.js";
import { sanitizeForLog, truncate } from "../utils/progressLogger.js";
import { minPositiveTimeoutMs, TimeoutError, withTimeout } from "../utils/concurrency.js";
import {
  DEFAULT_BASE_SNAPSHOT_HEARTBEAT_INTERVAL_MS,
  DEFAULT_BASE_SNAPSHOT_STALE_WARNING_MS,
  DEFAULT_SANDBOX_INFRASTRUCTURE_RETRY_ATTEMPTS,
  DEFAULT_SANDBOX_INFRASTRUCTURE_RETRY_INITIAL_BACKOFF_MS,
  DEFAULT_SANDBOX_REMOTE_UPLOAD_ARCHIVE_PATH,
  DEFAULT_SANDBOX_UPLOAD_ARCHIVE_NAME,
  DEFAULT_SETUP_OUTPUT_SNIPPET_CHARS,
  DEFAULT_UPLOAD_EXCLUDES,
  MANDATORY_UPLOAD_EXCLUDES,
} from "../sandbox/defaults.js";
import { resolveUploadExcludes } from "../sandbox/uploadExcludes.js";
import { buildUploadTarArgs, uploadArchiveEnvironment } from "../sandbox/uploadArchive.js";

export interface ExecResult {
  stdout: string;
  stderr: string;
  exitCode: number;
}

export class ModalSandboxManager implements TrajectoryRunManager {
  readonly client: ModalClient;
  private appPromise: Promise<App> | undefined;
  private readonly operationTimeoutMs: number | undefined;

  constructor(readonly config: ModalSandboxConfig, options: { operationTimeoutMs?: number | undefined } = {}) {
    this.operationTimeoutMs = options.operationTimeoutMs;
    this.client = new ModalClient(config.environment ? { environment: config.environment } : undefined);
  }

  async close(): Promise<void> {
    this.client.close();
  }

  async createBaseSnapshot(options: CreateBaseSnapshotOptions): Promise<string> {
    const progress = new BaseSnapshotProgressReporter(options.progress);
    let sandbox: SandboxHandle | undefined;
    try {
      sandbox = await progress.runPhase("creating_sandbox", "creating Modal sandbox from base image", {}, async () => {
        return await withTimeout(
          this.createSandboxFromBaseImage(),
          options.operationTimeoutMs ?? this.operationTimeoutMs,
          "Modal sandbox creation from base image timed out",
        );
      });
      const workingDir = options.workingDir;
      if (workingDir !== undefined) {
        await progress.runPhase("uploading_working_directory", "uploading working directory to Modal sandbox", {}, async () => {
          await uploadWorkingDirectory(
            sandbox! as Sandbox,
            workingDir,
            this.config.workdir,
            options.uploadExcludes,
            options.operationTimeoutMs ?? this.operationTimeoutMs,
          );
        });
      }
      const setupCommands = options.setupCommands ?? [];
      for (const [index, command] of setupCommands.entries()) {
        const commandFields = {
          commandIndex: index,
          commandCount: setupCommands.length,
          commandSummary: summarizeShellCommand(command),
        };
        await progress.runPhase(
          "running_setup_command",
          `running setup command ${index + 1}/${setupCommands.length}`,
          commandFields,
          async () => {
            const result = await this.exec(sandbox!, command, { workdir: this.config.workdir, timeoutMs: this.config.timeoutMs });
            await progress.emit("setup_output", "captured setup command output snippet", {
              ...commandFields,
              exitCode: result.exitCode,
              ...setupOutputSnippets(result),
            });
            if (result.exitCode !== 0) {
              throw new Error(setupCommandFailureMessage(command, result));
            }
            return result;
          },
        );
      }
      if (options.stateWriter !== undefined) {
        await progress.runPhase("writing_state", "writing root node state", {}, async () => {
          await withTimeout(
            options.stateWriter?.(sandbox!) ?? Promise.resolve(),
            options.operationTimeoutMs ?? this.operationTimeoutMs,
            "Modal root state write timed out",
          );
        });
      }
      const snapshotId = await progress.runPhase("snapshotting_filesystem", "creating Modal filesystem snapshot", {}, async () => {
        return await this.snapshot(sandbox!);
      });
      await progress.emit("completed", "created Modal base snapshot", { phase: "completed", snapshotId });
      return snapshotId;
    } catch (error) {
      await progress.emit("failed", `base snapshot failed: ${shortErrorMessage(error)}`, { phase: "failed" });
      throw markBaseSnapshotFailureProgress(error);
    } finally {
      await progress.close();
      if (sandbox !== undefined) await terminateQuietly(sandbox, modalCleanupTimeoutMs(options.operationTimeoutMs ?? this.operationTimeoutMs));
    }
  }

  async createSandboxFromSnapshot(snapshotId: string): Promise<SandboxHandle> {
    return (await this.withRetries(`Modal sandbox creation from snapshot ${snapshotId}`, async () => {
      return await this.withOperationTimeout(`Modal sandbox creation from snapshot ${snapshotId} timed out`, async () => {
        const app = await this.app();
        const image = await this.client.images.fromId(snapshotId);
        return await this.client.sandboxes.create(app, image, this.sandboxParams());
      });
    })) as SandboxHandle;
  }

  async snapshotExists(snapshotId: string): Promise<boolean> {
    try {
      await this.withOperationTimeout(`Modal snapshot lookup for ${snapshotId} timed out`, async () => {
        await this.client.images.fromId(snapshotId);
      });
      return true;
    } catch (error) {
      if (error instanceof TimeoutError) throw error;
      return false;
    }
  }

  async createSandboxFromBaseImage(): Promise<SandboxHandle> {
    return await this.withRetries("Modal sandbox creation from base image", async () => {
      return await this.withOperationTimeout("Modal sandbox creation from base image timed out", async () => {
        const app = await this.app();
        const image = await this.resolveBaseImage();
        return (await this.client.sandboxes.create(app, image, this.sandboxParams())) as SandboxHandle;
      });
    });
  }

  async snapshot(sandbox: SandboxHandle): Promise<string> {
    const modalSandbox = sandbox as Sandbox;
    const ttlMs = this.config.snapshotTtlMs ?? null;
    let lastError: unknown;
    for (let attempt = 1; attempt <= DEFAULT_SANDBOX_INFRASTRUCTURE_RETRY_ATTEMPTS; attempt += 1) {
      try {
        const image = await this.withOperationTimeout("Modal filesystem snapshot timed out", async () => {
          return await modalSandbox.snapshotFilesystem({ ttlMs });
        });
        return image.imageId;
      } catch (error) {
        lastError = error;
        if (error instanceof TimeoutError || attempt >= DEFAULT_SANDBOX_INFRASTRUCTURE_RETRY_ATTEMPTS || !isRetryableModalSnapshotFailure(error)) break;
        await sleep(DEFAULT_SANDBOX_INFRASTRUCTURE_RETRY_INITIAL_BACKOFF_MS * attempt);
      }
    }
    throw lastError;
  }

  async exec(
    sandbox: SandboxHandle,
    command: string,
    options: { workdir?: string | undefined; timeoutMs?: number | undefined; env?: Record<string, string> | undefined } = {},
  ): Promise<ExecResult> {
    const execParams = {
      mode: "text" as const,
      ...(options.workdir === undefined ? {} : { workdir: options.workdir }),
      ...(options.timeoutMs === undefined ? {} : { timeoutMs: options.timeoutMs }),
      ...(options.env === undefined ? {} : { env: options.env }),
    };
    const execTimeoutMs = minPositiveTimeoutMs([this.operationTimeoutMs, options.timeoutMs]);
    return await withTimeout(
      (async () => {
        const process = await sandbox.exec(["bash", "-lc", command], execParams);
        const [stdout, stderr, exitCode] = await Promise.all([process.stdout.readText(), process.stderr.readText(), process.wait()]);
        return { stdout, stderr, exitCode };
      })(),
      execTimeoutMs,
      `Modal exec timed out: ${summarizeShellCommand(command)}`,
    );
  }

  private async app(): Promise<App> {
    this.appPromise ??= this.client.apps.fromName(this.config.appName, {
      createIfMissing: true,
      ...(this.config.environment === undefined ? {} : { environment: this.config.environment }),
    });
    return await this.appPromise;
  }

  private async resolveBaseImage(): Promise<Image> {
    const image = this.config.baseImage;
    if (image.startsWith("im-")) return await this.client.images.fromId(image);
    return this.client.images.fromRegistry(image);
  }

  private sandboxParams(): SandboxCreateParams {
    return {
      workdir: this.config.workdir,
      ...(this.config.cpu === undefined ? {} : { cpu: this.config.cpu }),
      ...(this.config.memoryMiB === undefined ? {} : { memoryMiB: this.config.memoryMiB }),
      ...(this.config.encryptedPorts === undefined ? {} : { encryptedPorts: this.config.encryptedPorts }),
      ...(this.config.timeoutMs === undefined ? {} : { timeoutMs: this.config.timeoutMs }),
      ...(this.config.idleTimeoutMs === undefined ? {} : { idleTimeoutMs: this.config.idleTimeoutMs }),
    };
  }

  private async withOperationTimeout<T>(message: string, operation: () => Promise<T>): Promise<T> {
    return await withTimeout(operation(), this.operationTimeoutMs, message);
  }

  private async withRetries<T>(label: string, operation: () => Promise<T>): Promise<T> {
    let lastError: unknown;
    for (let attempt = 1; attempt <= DEFAULT_SANDBOX_INFRASTRUCTURE_RETRY_ATTEMPTS; attempt += 1) {
      try {
        return await operation();
      } catch (error) {
        lastError = error;
        if (error instanceof TimeoutError || attempt >= DEFAULT_SANDBOX_INFRASTRUCTURE_RETRY_ATTEMPTS || !isRetryableModalSnapshotFailure(error)) break;
        await sleep(DEFAULT_SANDBOX_INFRASTRUCTURE_RETRY_INITIAL_BACKOFF_MS * attempt);
      }
    }
    throw lastError instanceof Error ? lastError : new Error(`${label} failed: ${String(lastError)}`);
  }
}

async function uploadWorkingDirectory(
  sandbox: Sandbox,
  workingDir: string,
  remoteDir: string,
  uploadExcludes: string[] | undefined,
  operationTimeoutMs: number | undefined,
): Promise<void> {
  const tempDir = await mkdtemp(join(tmpdir(), "dari-training-modal-"));
  const archivePath = join(tempDir, DEFAULT_SANDBOX_UPLOAD_ARCHIVE_NAME);
  const excludes = resolveUploadExcludes(uploadExcludes);
  try {
    await runCommand("tar", buildUploadTarArgs(archivePath, workingDir, excludes), {
      timeoutMs: 300_000,
      env: uploadArchiveEnvironment(),
    });
    await withTimeout(sandbox.filesystem.makeDirectory(remoteDir, { createParents: true }), operationTimeoutMs, "Modal remote directory creation timed out");
    const remoteArchive = DEFAULT_SANDBOX_REMOTE_UPLOAD_ARCHIVE_PATH;
    await withTimeout(sandbox.filesystem.copyFromLocal(archivePath, remoteArchive), operationTimeoutMs, "Modal archive upload timed out");
    const extract = await withTimeout(
      sandbox.exec(["tar", "-xzf", remoteArchive, "-C", remoteDir], { mode: "text", timeoutMs: 300_000 }),
      operationTimeoutMs,
      "Modal archive extract start timed out",
    );
    const [stdout, stderr, exitCode] = await withTimeout(
      Promise.all([extract.stdout.readText(), extract.stderr.readText(), extract.wait()]),
      operationTimeoutMs,
      "Modal archive extract timed out",
    );
    if (exitCode !== 0) throw new Error(`tar extract failed with exit ${exitCode}\n${stderr || stdout}`);
    await withTimeout(sandbox.filesystem.remove(remoteArchive), operationTimeoutMs, "Modal remote archive cleanup timed out").catch(() => undefined);
  } finally {
    await rm(tempDir, { recursive: true, force: true });
  }
}

async function terminateQuietly(sandbox: SandboxHandle, timeoutMs?: number | undefined): Promise<void> {
  try {
    await withTimeout(sandbox.terminate(), timeoutMs, "Modal sandbox termination timed out");
  } catch {
    // Best-effort cleanup only.
  }
}

interface BaseSnapshotProgressFields {
  phase?: BaseSnapshotProgressPhase | undefined;
  commandIndex?: number | undefined;
  commandCount?: number | undefined;
  commandSummary?: string | undefined;
  exitCode?: number | null | undefined;
  stdoutSnippet?: string | undefined;
  stderrSnippet?: string | undefined;
  snapshotId?: string | undefined;
}

class BaseSnapshotProgressReporter {
  private readonly startedAtMs: number;
  private readonly nowMs: () => number;
  private readonly heartbeatIntervalMs: number | undefined;
  private readonly staleWarningMs: number | undefined;
  private readonly taskId: string | undefined;
  private readonly artifactPath: string | undefined;
  private readonly onProgress: ((event: BaseSnapshotProgressEvent) => void | Promise<void>) | undefined;
  private staleWarningTimer: ReturnType<typeof setTimeout> | undefined;
  private currentPhase: {
    phase: BaseSnapshotProgressPhase;
    message: string;
    startedAtMs: number;
    fields: BaseSnapshotProgressFields;
    staleWarningEmitted: boolean;
  };
  private heartbeatTimer: ReturnType<typeof setInterval> | undefined;
  private progressTail: Promise<void> = Promise.resolve();

  constructor(options: BaseSnapshotProgressOptions | undefined) {
    this.nowMs = options?.nowMs ?? (() => Date.now());
    this.startedAtMs = this.nowMs();
    this.heartbeatIntervalMs =
      options?.onProgress === undefined
        ? undefined
        : positiveInterval(options?.heartbeatIntervalMs ?? DEFAULT_BASE_SNAPSHOT_HEARTBEAT_INTERVAL_MS);
    this.staleWarningMs =
      options?.onProgress === undefined ? undefined : positiveInterval(options?.staleWarningMs ?? DEFAULT_BASE_SNAPSHOT_STALE_WARNING_MS);
    this.taskId = options?.taskId;
    this.artifactPath = options?.artifactPath;
    this.onProgress = options?.onProgress;
    this.currentPhase = {
      phase: "creating_sandbox",
      message: "creating Modal sandbox from base image",
      startedAtMs: this.startedAtMs,
      fields: {},
      staleWarningEmitted: false,
    };

    if (this.onProgress !== undefined && this.heartbeatIntervalMs !== undefined) {
      this.heartbeatTimer = setInterval(() => {
        this.emitHeartbeat();
      }, this.heartbeatIntervalMs);
      this.heartbeatTimer.unref?.();
    }
    this.scheduleStaleWarning();
  }

  async runPhase<T>(
    phase: BaseSnapshotProgressPhase,
    message: string,
    fields: BaseSnapshotProgressFields,
    fn: () => Promise<T>,
  ): Promise<T> {
    this.currentPhase = {
      phase,
      message,
      startedAtMs: this.nowMs(),
      fields,
      staleWarningEmitted: false,
    };
    this.scheduleStaleWarning();
    await this.emit("phase_started", message, { ...fields, phase });
    const result = await fn();
    await this.emit("phase_completed", `${message} completed`, { ...fields, phase });
    return result;
  }

  async emit(eventType: BaseSnapshotProgressEventType, message: string, fields: BaseSnapshotProgressFields = {}): Promise<void> {
    if (eventType === "completed" || eventType === "failed") this.stopTimers();
    const phase = fields.phase ?? this.currentPhase.phase;
    const now = this.nowMs();
    const event: BaseSnapshotProgressEvent = {
      schemaVersion: 1,
      kind: "sandbox_base_snapshot_progress",
      eventType,
      phase,
      message: sanitizeForLog(message),
      createdAt: new Date(now).toISOString(),
      elapsedMs: Math.max(0, now - this.startedAtMs),
      phaseElapsedMs: Math.max(0, now - this.currentPhase.startedAtMs),
      ...(this.taskId === undefined ? {} : { taskId: this.taskId }),
      ...(this.artifactPath === undefined ? {} : { artifactPath: this.artifactPath }),
      ...(this.heartbeatIntervalMs === undefined ? {} : { heartbeatIntervalMs: this.heartbeatIntervalMs }),
      ...(this.staleWarningMs === undefined ? {} : { staleWarningMs: this.staleWarningMs }),
      ...optionalProgressFields(fields),
    };
    await this.queue(event);
  }

  async close(): Promise<void> {
    this.stopTimers();
    await this.progressTail;
  }

  private stopTimers(): void {
    if (this.heartbeatTimer !== undefined) {
      clearInterval(this.heartbeatTimer);
      this.heartbeatTimer = undefined;
    }
    if (this.staleWarningTimer !== undefined) {
      clearTimeout(this.staleWarningTimer);
      this.staleWarningTimer = undefined;
    }
  }

  private emitHeartbeat(): void {
    const fields = { ...this.currentPhase.fields, phase: this.currentPhase.phase };
    void this.emit("heartbeat", `${this.currentPhase.message} still running`, fields);
  }

  private scheduleStaleWarning(): void {
    if (this.staleWarningTimer !== undefined) clearTimeout(this.staleWarningTimer);
    if (this.onProgress === undefined || this.staleWarningMs === undefined) return;
    this.staleWarningTimer = setTimeout(() => {
      this.emitStaleWarning();
    }, this.staleWarningMs);
    this.staleWarningTimer.unref?.();
  }

  private emitStaleWarning(): void {
    if (this.currentPhase.staleWarningEmitted) return;
    this.currentPhase.staleWarningEmitted = true;
    const fields = { ...this.currentPhase.fields, phase: this.currentPhase.phase };
    void this.emit("stale_warning", `${this.currentPhase.message} has been running longer than the stale warning threshold`, fields);
  }

  private async queue(event: BaseSnapshotProgressEvent): Promise<void> {
    if (this.onProgress === undefined) return;
    this.progressTail = this.progressTail.then(async () => {
      try {
        await this.onProgress?.(event);
      } catch {
        // Progress reporting must never fail Modal setup or sandbox cleanup.
      }
    });
    await this.progressTail;
  }
}

function optionalProgressFields(fields: BaseSnapshotProgressFields): Partial<BaseSnapshotProgressEvent> {
  return {
    ...(fields.commandIndex === undefined ? {} : { commandIndex: fields.commandIndex }),
    ...(fields.commandCount === undefined ? {} : { commandCount: fields.commandCount }),
    ...(fields.commandSummary === undefined ? {} : { commandSummary: fields.commandSummary }),
    ...(fields.exitCode === undefined ? {} : { exitCode: fields.exitCode }),
    ...(fields.stdoutSnippet === undefined ? {} : { stdoutSnippet: fields.stdoutSnippet }),
    ...(fields.stderrSnippet === undefined ? {} : { stderrSnippet: fields.stderrSnippet }),
    ...(fields.snapshotId === undefined ? {} : { snapshotId: fields.snapshotId }),
  };
}

export function isRetryableModalSnapshotFailure(error: unknown): boolean {
  const message = error instanceof Error ? `${error.name}: ${error.message}` : String(error);
  return /TimeoutError|Timeout expired|deadline exceeded|temporarily unavailable|connection reset|ECONNRESET|socket hang up|fetch failed|rate limit|resource exhausted|too many requests|unavailable|\b429\b|\b502\b|\b503\b|\b504\b/i.test(
    message,
  );
}

function setupCommandFailureMessage(command: string, result: ExecResult): string {
  const output = setupOutputSnippets(result);
  const snippet = output.stderrSnippet ?? output.stdoutSnippet ?? "no setup output captured";
  return `Base setup command failed with exit ${result.exitCode}: ${summarizeShellCommand(command)}\n${snippet}`;
}

function setupOutputSnippets(result: ExecResult): { stdoutSnippet?: string | undefined; stderrSnippet?: string | undefined } {
  return {
    ...(result.stdout.trim().length === 0 ? {} : { stdoutSnippet: boundedSnippet(result.stdout) }),
    ...(result.stderr.trim().length === 0 ? {} : { stderrSnippet: boundedSnippet(result.stderr) }),
  };
}

function boundedSnippet(value: string): string {
  const sanitized = sanitizeForLog(value);
  if (sanitized.length <= DEFAULT_SETUP_OUTPUT_SNIPPET_CHARS) return sanitized;
  return `...${sanitized.slice(-(DEFAULT_SETUP_OUTPUT_SNIPPET_CHARS - 3))}`;
}

function summarizeShellCommand(command: string): string {
  return truncate(sanitizeForLog(command.replace(/\s+/g, " ").trim()), 240);
}

function shortErrorMessage(error: unknown): string {
  const message = error instanceof Error ? error.message : String(error);
  return sanitizeForLog(message.split(/\r?\n/).find((line) => line.trim().length > 0)?.trim() ?? "unknown error");
}

function positiveInterval(value: number | undefined): number | undefined {
  if (value === undefined || value <= 0) return undefined;
  return value;
}

async function sleep(ms: number): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, ms));
}
