// E2B implementation of the sandbox manager the trajectory runtime uses.
// Each task's base image becomes an E2B template (built once, then reused by
// name); every turn's state is an E2B snapshot, and trajectories fork from
// them the same way they fork from Modal images.
import { createHash } from "node:crypto";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { type BuildOptions, CommandExitError, Sandbox, Template, type TemplateClass } from "e2b";

import type { ModalSandboxConfig } from "../modal/types.js";
import {
  DEFAULT_SANDBOX_INFRASTRUCTURE_RETRY_ATTEMPTS,
  DEFAULT_SANDBOX_INFRASTRUCTURE_RETRY_INITIAL_BACKOFF_MS,
  DEFAULT_SANDBOX_REMOTE_UPLOAD_ARCHIVE_PATH,
  DEFAULT_SANDBOX_UPLOAD_ARCHIVE_NAME,
} from "../sandbox/defaults.js";
import {
  markBaseSnapshotFailureProgress,
  type CreateBaseSnapshotOptions,
  type SandboxExecParams,
  type SandboxHandle,
  type SandboxProcess,
  type TrajectoryRunManager,
} from "../sandbox/runtime.js";
import { buildUploadTarArgs, uploadArchiveEnvironment } from "../sandbox/uploadArchive.js";
import { resolveUploadExcludes } from "../sandbox/uploadExcludes.js";
import { AsyncSemaphore, TimeoutError, withTimeout } from "../utils/concurrency.js";
import { runCommand } from "../utils/process.js";

// E2B allows 20 concurrent template builds on Hobby and Pro, counting builds
// another process started.
const MAX_CONCURRENT_TEMPLATE_BUILDS = 10;
const TEMPLATE_BUILD_LIMIT_RETRY_MS = 30_000;
// The team's concurrent sandbox cap (Hobby 20) is shared by every run, so a
// create that hits it waits for a slot instead of failing the trajectory.
export const SANDBOX_LIMIT_RETRY_MS = 15_000;
export const SANDBOX_LIMIT_MAX_WAIT_MS = 60 * 60 * 1000;
export const E2B_TEMPLATE_CPU_COUNT = 2;
export const E2B_TEMPLATE_MEMORY_MB = 4096;
// E2B's Hobby plan caps a sandbox at 1 h (Pro allows 24 h), and a sandbox the
// runner loses track of keeps billing until its timeout. So a sandbox's
// timeout is an hour from its last use: every command pushes it out again once
// it is more than EXTEND_AFTER_MS old, and an abandoned sandbox dies an hour
// after its last command.
const SANDBOX_TIMEOUT_MS = 60 * 60 * 1000;
const EXTEND_AFTER_MS = 10 * 60 * 1000;
// Template builds pull multi-GB SWE-bench images.
const TEMPLATE_BUILD_TIMEOUT_MS = 30 * 60 * 1000;

const templateBuilds = new Map<string, Promise<string>>();
const buildSlots = new AsyncSemaphore(MAX_CONCURRENT_TEMPLATE_BUILDS);

/**
 * Builds a template in one of this process's build slots, waiting out E2B's
 * team-wide concurrent build limit (other runs' builds count against it).
 */
export async function buildE2BTemplate(
  template: TemplateClass,
  name: string,
  options: Omit<BuildOptions, "alias">,
): Promise<void> {
  await buildSlots.runExclusive(async () => {
    for (;;) {
      try {
        await Template.build(template, name, options);
        return;
      } catch (error) {
        if (!(error instanceof Error && /concurrent template builds/i.test(error.message))) throw error;
        await new Promise((resolve) => setTimeout(resolve, TEMPLATE_BUILD_LIMIT_RETRY_MS));
      }
    }
  });
}

export class E2BSandboxManager implements TrajectoryRunManager {
  // Every snapshot this process made, so cleanup also reaches ones that no
  // stored trajectory result records (a turn that failed after its snapshot).
  private readonly createdSnapshots = new Set<string>();

  constructor(
    readonly config: ModalSandboxConfig,
    private readonly options: { operationTimeoutMs?: number | undefined } = {},
  ) {}

  async close(): Promise<void> {}

  async createBaseSnapshot(options: CreateBaseSnapshotOptions): Promise<string> {
    let sandbox: E2BSandboxHandle | undefined;
    const timeoutMs = options.operationTimeoutMs ?? this.options.operationTimeoutMs;
    try {
      const template = this.config.template ?? await withTimeout(
        ensureTemplate(this.config.baseImage, this.config.workdir),
        TEMPLATE_BUILD_TIMEOUT_MS,
        `E2B template build for ${this.config.baseImage} timed out`,
      );
      sandbox = await this.withRetries("E2B sandbox creation from template", async () =>
        wrap(await Sandbox.create(template, this.sandboxOptions()))
      );
      const live = sandbox;
      if (options.workingDir !== undefined) {
        await withTimeout(
          uploadWorkingDirectory(live, options.workingDir, this.config.workdir, options.uploadExcludes),
          timeoutMs,
          "E2B working directory upload timed out",
        );
      }
      for (const command of options.setupCommands ?? []) {
        const process = await live.exec(["bash", "-lc", command], {
          workdir: this.config.workdir,
          ...(timeoutMs === undefined ? {} : { timeoutMs }),
        });
        const exitCode = await process.wait();
        if (exitCode !== 0) {
          throw new Error(`Base setup command failed with exit ${exitCode}: ${await process.stderr.readText()}`);
        }
      }
      await withTimeout(
        options.stateWriter?.(live) ?? Promise.resolve(),
        timeoutMs,
        "E2B root state write timed out",
      );
      return await this.snapshot(live);
    } catch (error) {
      throw markBaseSnapshotFailureProgress(error);
    } finally {
      await sandbox?.terminate().catch(() => undefined);
    }
  }

  async createSandboxFromSnapshot(
    snapshotId: string,
    options: { env?: Record<string, string> | undefined } = {},
  ): Promise<SandboxHandle> {
    return await this.withRetries(`E2B sandbox creation from snapshot ${snapshotId}`, async () =>
      wrap(await Sandbox.create(snapshotId, this.sandboxOptions(options.env)))
    );
  }

  async snapshot(sandbox: SandboxHandle): Promise<string> {
    const { snapshotId } = await this.withRetries("E2B snapshot", async () =>
      await (sandbox as E2BSandboxHandle).sandbox.createSnapshot()
    );
    this.createdSnapshots.add(snapshotId);
    return snapshotId;
  }

  // E2B has no snapshot lookup, so existence is proven by starting from it.
  // Only a 404 means missing; rate limits, the team sandbox cap, and timeouts
  // are failures, not a cache miss or an unresumable trajectory.
  async snapshotExists(snapshotId: string): Promise<boolean> {
    try {
      const sandbox = await this.withRetries(`E2B snapshot check for ${snapshotId}`, async () =>
        await Sandbox.create(snapshotId, this.sandboxOptions())
      );
      await sandbox.kill().catch(() => undefined);
      return true;
    } catch (error) {
      if (isMissingSnapshot(error)) return false;
      throw error;
    }
  }

  // Deletes the given snapshots plus every one this process made, except
  // `keep`. Best effort: a failed delete only leaves storage behind.
  async discardSnapshots(snapshotIds: Iterable<string>, keep: ReadonlySet<string>): Promise<void> {
    const doomed = [...new Set([...snapshotIds, ...this.createdSnapshots])].filter((id) => !keep.has(id));
    for (const id of doomed) this.createdSnapshots.delete(id);
    await Promise.all(doomed.map(async (id) => await Sandbox.deleteSnapshot(id).catch(() => false)));
  }

  private sandboxOptions(env = this.config.env) {
    return { timeoutMs: SANDBOX_TIMEOUT_MS, ...(env === undefined ? {} : { envs: env }) };
  }

  private async withRetries<T>(label: string, operation: () => Promise<T>): Promise<T> {
    let lastError: unknown;
    const waitUntil = Date.now() + SANDBOX_LIMIT_MAX_WAIT_MS;
    for (let attempt = 1; attempt <= DEFAULT_SANDBOX_INFRASTRUCTURE_RETRY_ATTEMPTS; attempt += 1) {
      try {
        return await withTimeout(operation(), this.options.operationTimeoutMs, `${label} timed out`);
      } catch (error) {
        lastError = error;
        if (isSandboxLimit(error) && Date.now() < waitUntil) {
          attempt -= 1;
          await new Promise((resolve) => setTimeout(resolve, SANDBOX_LIMIT_RETRY_MS));
          continue;
        }
        // A timed-out create may still finish on E2B's side; retrying would
        // start another sandbox on top of it, so a timeout is final (as on Modal).
        if (
          error instanceof TimeoutError ||
          attempt >= DEFAULT_SANDBOX_INFRASTRUCTURE_RETRY_ATTEMPTS ||
          !isRetryableE2BFailure(error)
        ) {
          break;
        }
        await new Promise((resolve) =>
          setTimeout(resolve, DEFAULT_SANDBOX_INFRASTRUCTURE_RETRY_INITIAL_BACKOFF_MS * attempt)
        );
      }
    }
    throw lastError instanceof Error ? lastError : new Error(`${label} failed: ${String(lastError)}`);
  }
}

// Templates are named by content, so every run and manager shares one build
// per base image.
export function templateName(baseImage: string, workdir: string): string {
  const digest = createHash("sha256").update(`${baseImage}\u0000${workdir}`).digest("hex");
  return `dari-grpo-${digest.slice(0, 20)}`;
}

async function ensureTemplate(baseImage: string, workdir: string): Promise<string> {
  const name = templateName(baseImage, workdir);
  let build = templateBuilds.get(name);
  if (build === undefined) {
    build = (async () => {
      if (await Template.exists(name)) return name;
      const template = Template().fromImage(baseImage).setUser("root").setWorkdir(workdir);
      await buildE2BTemplate(template, name, {
        cpuCount: E2B_TEMPLATE_CPU_COUNT,
        memoryMB: E2B_TEMPLATE_MEMORY_MB,
      });
      return name;
    })();
    templateBuilds.set(name, build);
    build.catch(() => templateBuilds.delete(name));
  }
  return await build;
}

export class E2BSandboxHandle implements SandboxHandle {
  private extendedAt = Date.now();

  constructor(readonly sandbox: Sandbox) {}

  // Keeps a sandbox that is still in use alive past its hour. Every command
  // and file operation counts as use.
  private async keepAlive(): Promise<void> {
    if (Date.now() - this.extendedAt < EXTEND_AFTER_MS) return;
    this.extendedAt = Date.now();
    await this.sandbox.setTimeout(SANDBOX_TIMEOUT_MS);
  }

  get sandboxId(): string {
    return this.sandbox.sandboxId;
  }

  readonly filesystem = {
    stat: async (path: string) => {
      await this.keepAlive();
      const info = await this.sandbox.files.getInfo(path);
      return { type: info.type === "dir" ? "directory" : "file" };
    },
    listFiles: async (path: string) => {
      await this.keepAlive();
      return (await this.sandbox.files.list(path)).map((entry) => ({
        name: entry.name,
        type: entry.type === "dir" ? "directory" : "file",
      }));
    },
    readBytes: async (path: string) => {
      await this.keepAlive();
      return await this.sandbox.files.read(path, { format: "bytes" });
    },
    readText: async (path: string) => {
      await this.keepAlive();
      return await this.sandbox.files.read(path);
    },
    writeText: async (content: string, path: string) => {
      await this.keepAlive();
      await this.sandbox.files.write(path, content);
    },
    makeDirectory: async (path: string) => {
      await this.keepAlive();
      await this.sandbox.files.makeDir(path);
    },
  };

  async exec(command: string[], params: SandboxExecParams = {}): Promise<SandboxProcess> {
    await this.keepAlive();
    const result = this.sandbox.commands
      .run(command.map(shellQuote).join(" "), {
        ...(params.workdir === undefined ? {} : { cwd: params.workdir }),
        ...(params.env === undefined ? {} : { envs: params.env }),
        // 0 lifts E2B's 60 s default; callers bound commands themselves.
        timeoutMs: params.timeoutMs ?? 0,
      })
      .then(
        (done) => ({ stdout: done.stdout, stderr: done.stderr, exitCode: done.exitCode }),
        (error: unknown) => {
          if (error instanceof CommandExitError) {
            return { stdout: error.stdout, stderr: error.stderr, exitCode: error.exitCode };
          }
          throw error;
        },
      );
    return {
      stdout: { readText: async () => (await result).stdout },
      stderr: { readText: async () => (await result).stderr },
      wait: async () => (await result).exitCode,
    };
  }

  async terminate(): Promise<void> {
    await this.sandbox.kill();
  }
}

function wrap(sandbox: Sandbox): E2BSandboxHandle {
  return new E2BSandboxHandle(sandbox);
}

async function uploadWorkingDirectory(
  sandbox: E2BSandboxHandle,
  workingDir: string,
  remoteDir: string,
  uploadExcludes: string[] | undefined,
): Promise<void> {
  const tempDir = await mkdtemp(join(tmpdir(), "dari-training-e2b-"));
  const archivePath = join(tempDir, DEFAULT_SANDBOX_UPLOAD_ARCHIVE_NAME);
  try {
    await runCommand(
      "tar",
      buildUploadTarArgs(archivePath, workingDir, resolveUploadExcludes(uploadExcludes)),
      { timeoutMs: 300_000, env: uploadArchiveEnvironment() },
    );
    const archive = await readFile(archivePath);
    await sandbox.sandbox.files.write(
      DEFAULT_SANDBOX_REMOTE_UPLOAD_ARCHIVE_PATH,
      archive.buffer.slice(archive.byteOffset, archive.byteOffset + archive.byteLength) as ArrayBuffer,
    );
    const extract = await sandbox.exec(
      [
        "bash",
        "-lc",
        `mkdir -p ${shellQuote(remoteDir)} && tar -xzf ${DEFAULT_SANDBOX_REMOTE_UPLOAD_ARCHIVE_PATH} -C ${shellQuote(remoteDir)} && rm -f ${DEFAULT_SANDBOX_REMOTE_UPLOAD_ARCHIVE_PATH}`,
      ],
      { timeoutMs: 300_000 },
    );
    const exitCode = await extract.wait();
    if (exitCode !== 0) throw new Error(`tar extract failed with exit ${exitCode}\n${await extract.stderr.readText()}`);
  } finally {
    await rm(tempDir, { recursive: true, force: true });
  }
}

function shellQuote(value: string): string {
  return /^[A-Za-z0-9_\/.:=@%+-]+$/.test(value) ? value : `'${value.replaceAll("'", `'\\''`)}'`;
}

export function isMissingSnapshot(error: unknown): boolean {
  return error instanceof Error && /\b404\b[^\n]*not found/i.test(error.message);
}

export function isSandboxLimit(error: unknown): boolean {
  return error instanceof Error && /maximum number of concurrent E2B sandboxes/i.test(error.message);
}

export function isRetryableE2BFailure(error: unknown): boolean {
  const message = error instanceof Error ? `${error.name}: ${error.message}` : String(error);
  // Timeouts are deliberately absent: a create that timed out on the client
  // may have succeeded on E2B's side, and retrying would start a second
  // sandbox while the first bills until its timeout.
  if (/time(?:d)? ?out/i.test(message)) return false;
  // "Unexpected end of JSON input": E2B's API answered with an empty body.
  return /RateLimit|ServiceBusy|temporarily unavailable|ECONNRESET|socket hang up|socket connection was closed unexpectedly|fetch failed|Unexpected end of JSON input|\b429\b|\b502\b|\b503\b|\b504\b/i.test(
    message,
  );
}
