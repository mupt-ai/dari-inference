import { randomUUID } from "node:crypto";
import { fork, spawn } from "node:child_process";
import { createWriteStream } from "node:fs";
import { copyFile, mkdir, readFile, rm, stat, writeFile } from "node:fs/promises";
import path from "node:path";
import { pipeline } from "node:stream/promises";
import { fileURLToPath } from "node:url";
import { KeyManagementServiceClient } from "@google-cloud/kms";
import { Storage } from "@google-cloud/storage";
import { CommandExitError, FileType, Sandbox } from "e2b";
import pg from "pg";
import type { Pool as PgPool, PoolClient } from "pg";
import * as tar from "tar";

import { buildRuntimeEnv } from "./runtime-env.js";

const { Pool } = pg;
type E2BSandbox = Awaited<ReturnType<typeof Sandbox.create>>;

type SandboxCommandOutput = {
  exitCode: number;
  stdout: string;
  stderr: string;
  error?: string;
};

type SandboxShell = {
  commands: {
    run(
      command: string,
      options: {
        cwd?: string;
        envs?: Record<string, string>;
        timeoutMs: number;
        onStdout: (data: string) => void;
        onStderr: (data: string) => void;
      },
    ): Promise<SandboxCommandOutput>;
  };
};

type SandboxWorkspace = {
  files: {
    makeDir(path: string): Promise<boolean>;
  };
};

type SandboxStateReader = {
  files: {
    exists(path: string): Promise<boolean>;
    read(path: string, options?: unknown): Promise<unknown>;
  };
};

const SANDBOX_WORKSPACE_ROOT = "/workspace";

export type ClaimedMessage = {
  messageId: string;
  sessionId: string;
  organizationId: string;
  userId?: string | null;
  agentId: string;
  versionId: string;
  attempt: number;
  parts: Array<Record<string, unknown>>;
  manifest: Record<string, unknown>;
  runtimeMetadata: Record<string, unknown>;
  sourceBucket: string;
  sourceObjectKey: string;
  stateBucket: string | null;
  stateObjectKey: string | null;
  internetAccess: boolean;
};

export type FlueConfig = {
  agent: string;
  buildCommand?: string;
  routingRouterId?: string;
  session: string;
};

type MessageCompletion = {
  status: "completed" | "failed";
  output: unknown;
  text: string | null;
  events: unknown[];
};

export type Settings = {
  databaseUrl: string;
  workerId: string;
  pollIntervalMs: number;
  leaseSeconds: number;
  runTimeoutMs: number;
  sandboxTimeoutMs: number;
  workDir: string;
  sourceStoreBackend: "filesystem" | "gcs";
  sourceFilesystemRoot: string;
  sourceBucket: string;
  executionMode: "local" | "e2b";
  e2bApiKey?: string;
  e2bTemplate?: string;
  e2bAllowInternetAccess: boolean;
  routingBaseUrl?: string;
  routingInternalToken?: string;
};

type RuntimeDeps = {
  pool?: PgPool;
  storage?: Storage;
  kms?: KeyManagementServiceClient;
};

type Runtime = {
  settings: Settings;
  pool: PgPool;
  storage?: Storage;
  kms?: KeyManagementServiceClient;
  ownsPool: boolean;
};

let runtime: Runtime | null = null;
let stopping = false;

export function configureRuntimeForTests(settings: Settings, deps: RuntimeDeps = {}) {
  runtime = createRuntime(settings, deps);
}

export async function closeRuntimeForTests() {
  await closeRuntime();
}

function createRuntime(settings: Settings, deps: RuntimeDeps = {}): Runtime {
  return {
    settings,
    pool: deps.pool ?? new Pool({ connectionString: settings.databaseUrl }),
    storage: deps.storage,
    kms: deps.kms,
    ownsPool: deps.pool === undefined,
  };
}

function getRuntime(): Runtime {
  if (!runtime) runtime = createRuntime(loadSettings());
  return runtime;
}

function getSettings(): Settings {
  return getRuntime().settings;
}

function getPool(): PgPool {
  return getRuntime().pool;
}

function getStorage(): Storage {
  const active = getRuntime();
  active.storage ??= new Storage();
  return active.storage;
}

function getKms(): KeyManagementServiceClient {
  const active = getRuntime();
  active.kms ??= new KeyManagementServiceClient();
  return active.kms;
}

async function closeRuntime() {
  const active = runtime;
  runtime = null;
  if (active?.ownsPool) await active.pool.end();
}

function installSignalHandlers() {
  process.on("SIGTERM", () => {
    stopping = true;
  });
  process.on("SIGINT", () => {
    stopping = true;
  });
}

if (isMainModule()) {
  installSignalHandlers();
  main().catch((error) => {
    console.error("flue_worker.fatal", error);
    process.exit(1);
  });
}

async function main() {
  const settings = getSettings();
  await mkdir(settings.workDir, { recursive: true });
  console.log("flue_worker.start", { workerId: settings.workerId });
  while (!stopping) {
    const claimed = await claimNextMessage();
    if (!claimed) {
      await sleep(settings.pollIntervalMs);
      continue;
    }
    await processClaimedMessage(claimed).catch(async (error) => {
      console.error("flue_worker.message_failed", {
        messageId: claimed.messageId,
        sessionId: claimed.sessionId,
        error,
      });
      await completeMessage(claimed, {
        status: "failed",
        output: { error: publicError(error) },
        text: null,
        events: [],
      });
    });
  }
  await closeRuntime();
  console.log("flue_worker.stop");
}

async function processClaimedMessage(message: ClaimedMessage) {
  const settings = getSettings();
  if (settings.executionMode === "e2b") {
    await processClaimedMessageInSandbox(message);
    return;
  }

  const flue = flueConfig(message);
  const projectDir = await materializeProject(message);
  const stateFile = await materializeState(message);
  const env = await runtimeEnv(message, flue);
  const result = await runFlue(projectDir, stateFile, flue, message, env);
  try {
    const statePersisted = await persistState(message, stateFile);
    if (!statePersisted) return;
    await completeMessage(message, {
      status: "completed",
      output: { text: result.text, flue: result.result ?? null },
      text: result.text,
      events: result.events,
    });
  } finally {
    await result.stop();
  }
}

async function processClaimedMessageInSandbox(message: ClaimedMessage) {
  const flue = flueConfig(message);
  let sandbox: E2BSandbox | null = null;
  const stateFile = sandboxStateFile(message);
  let completed = false;
  try {
    sandbox = await acquireFlueRuntimeSandbox(message);
    const projectDir = await materializeProjectInSandbox(message, sandbox);
    await materializeStateInSandbox(message, sandbox, stateFile);
    const env = await runtimeEnv(message, flue);
    const result = await runFlueInSandbox(sandbox, projectDir, stateFile, flue, message, env);
    const stateBytes = await readStateBytesFromSandbox(sandbox, stateFile);
    completed = await completeMessageWithStateBytes(message, stateBytes, {
      status: "completed",
      output: { text: result.text, flue: result.result ?? null },
      text: result.text,
      events: result.events,
    });
  } catch (error) {
    completed = await completeSandboxFailure(message, sandbox, stateFile, error);
  }
  if (!completed) await recordLeaseLossAfterTurn(message);
}

export async function completeSandboxFailureForTests(
  message: ClaimedMessage,
  sandbox: SandboxStateReader | null,
  stateFile: string,
  error: unknown,
): Promise<boolean> {
  return await completeSandboxFailure(message, sandbox, stateFile, error);
}

async function completeSandboxFailure(
  message: ClaimedMessage,
  sandbox: SandboxStateReader | null,
  stateFile: string,
  error: unknown,
): Promise<boolean> {
  console.error("flue_worker.sandbox_message_failed", {
    messageId: message.messageId,
    sessionId: message.sessionId,
    error,
  });
  const stateBytes = sandbox ? await readStateBytesFromSandboxAfterFailure(message, sandbox, stateFile) : null;
  return await completeMessageWithStateBytes(message, stateBytes, {
    status: "failed",
    output: { error: publicError(error) },
    text: null,
    events: [],
  });
}

async function acquireFlueRuntimeSandbox(message: ClaimedMessage): Promise<E2BSandbox> {
  const existing = await loadSessionSandboxHandle(message.sessionId);
  let staleSandboxId: string | undefined;
  if (existing?.sandboxId) {
    const connected = await connectExistingFlueRuntimeSandbox(existing.sandboxId).catch((error) => {
      console.warn("flue_worker.sandbox_reconnect_failed", { sessionId: message.sessionId, sandboxId: existing.sandboxId, error });
      return null;
    });
    if (connected) {
      await ensureSandboxWorkspace(connected);
      await markSessionSandboxActive(existing.id, message);
      return connected;
    }
    staleSandboxId = existing.sandboxId;
  }

  if (staleSandboxId) await releaseStaleFlueRuntimeSandbox(staleSandboxId);

  const sandbox = await createFlueRuntimeSandbox(message);
  try {
    await ensureSandboxWorkspace(sandbox);
    await persistSessionSandboxHandle(existing?.id ?? prefixedId("sbx"), message, sandbox.sandboxId);
    return sandbox;
  } catch (error) {
    await releaseCreatedFlueRuntimeSandboxAfterFailure(sandbox.sandboxId, error);
    throw error;
  }
}

async function loadSessionSandboxHandle(sessionId: string): Promise<{ id: string; sandboxId: string | null } | null> {
  const client = await getPool().connect();
  try {
    const result = await client.query(
      `select id, provider_handle_json
       from session_sandboxes
       where session_id = $1
       limit 1`,
      [sessionId],
    );
    const row = result.rows[0];
    if (!row) return null;
    const handle = objectValue(row.provider_handle_json);
    return { id: String(row.id), sandboxId: stringValue(handle?.sandbox_id) };
  } finally {
    client.release();
  }
}

async function connectExistingFlueRuntimeSandbox(sandboxId: string): Promise<E2BSandbox> {
  const settings = getSettings();
  if (!settings.e2bApiKey) throw new Error("E2B_API_KEY is required for E2B Flue execution.");
  return await Sandbox.connect(sandboxId, {
    apiKey: settings.e2bApiKey,
    timeoutMs: settings.sandboxTimeoutMs,
  });
}

type SandboxKiller = (sandboxId: string, opts: { apiKey: string; requestTimeoutMs: number }) => Promise<boolean>;

const defaultSandboxKiller: SandboxKiller = async (sandboxId, opts) => await Sandbox.kill(sandboxId, opts);

async function releaseStaleFlueRuntimeSandbox(sandboxId: string, killSandbox: SandboxKiller = defaultSandboxKiller) {
  const killed = await killFlueRuntimeSandbox(sandboxId, killSandbox);
  console.warn("flue_worker.sandbox_stale_released", { sandboxId, released: killed });
}

async function releaseCreatedFlueRuntimeSandboxAfterFailure(sandboxId: string, originalError: unknown) {
  try {
    const killed = await killFlueRuntimeSandbox(sandboxId);
    console.warn("flue_worker.sandbox_create_released_after_failure", { sandboxId, released: killed, error: publicError(originalError) });
  } catch (cleanupError) {
    console.error("flue_worker.sandbox_create_release_failed", { sandboxId, error: cleanupError, originalError });
    throw new Error(`Failed to release E2B sandbox ${sandboxId} after setup failure: ${publicError(cleanupError).message}`, {
      cause: originalError,
    });
  }
}

async function killFlueRuntimeSandbox(sandboxId: string, killSandbox: SandboxKiller = defaultSandboxKiller): Promise<boolean> {
  const settings = getSettings();
  if (!settings.e2bApiKey) throw new Error("E2B_API_KEY is required for E2B Flue execution.");
  return await killSandbox(sandboxId, {
    apiKey: settings.e2bApiKey,
    requestTimeoutMs: Math.min(settings.sandboxTimeoutMs, 30_000),
  });
}

export async function releaseStaleFlueRuntimeSandboxForTests(sandboxId: string, killSandbox: SandboxKiller) {
  await releaseStaleFlueRuntimeSandbox(sandboxId, killSandbox);
}

async function createFlueRuntimeSandbox(message: ClaimedMessage): Promise<E2BSandbox> {
  const settings = getSettings();
  if (!settings.e2bApiKey) throw new Error("E2B_API_KEY is required for E2B Flue execution.");
  return await Sandbox.create({
    apiKey: settings.e2bApiKey,
    ...(settings.e2bTemplate ? { template: settings.e2bTemplate } : {}),
    timeoutMs: settings.sandboxTimeoutMs,
    allowInternetAccess: sandboxAllowInternetAccess(message),
    lifecycle: { onTimeout: "pause", autoResume: true },
    metadata: {
      session_id: message.sessionId,
      message_id: message.messageId,
      version_id: message.versionId,
      worker_id: settings.workerId,
    },
  });
}

export function sandboxAllowInternetAccessForTests(message: ClaimedMessage): boolean {
  return sandboxAllowInternetAccess(message);
}

function sandboxAllowInternetAccess(message: ClaimedMessage): boolean {
  const settings = getSettings();
  return settings.e2bAllowInternetAccess && message.internetAccess;
}

export function assertSandboxSourceBuildAllowedForTests(message: ClaimedMessage) {
  assertSandboxSourceBuildAllowed(message);
}

function assertSandboxSourceBuildAllowed(message: ClaimedMessage) {
  if (sandboxAllowInternetAccess(message)) return;
  throw new Error(
    "Source-only Flue archives require sandbox internet access during E2B materialization. Publish a prebuilt Flue archive or create the session with internet_access enabled.",
  );
}

async function ensureSandboxWorkspace(sandbox: SandboxWorkspace) {
  await sandbox.files.makeDir(SANDBOX_WORKSPACE_ROOT);
}

export async function ensureSandboxWorkspaceForTests(sandbox: SandboxWorkspace) {
  await ensureSandboxWorkspace(sandbox);
}

async function markSessionSandboxActive(sessionSandboxId: string, message: ClaimedMessage) {
  const client = await getPool().connect();
  try {
    await client.query(
      `update session_sandboxes
       set status = 'active', version_id = $2, updated_at = now()
       where id = $1`,
      [sessionSandboxId, message.versionId],
    );
  } finally {
    client.release();
  }
}

async function persistSessionSandboxHandle(sessionSandboxId: string, message: ClaimedMessage, sandboxId: string) {
  const client = await getPool().connect();
  try {
    await client.query(
      `insert into session_sandboxes (
         id, session_id, name, version_id, provider, status, provider_handle_json, metadata_json, created_at, updated_at
       ) values ($1, $2, 'flue-runtime', $3, 'e2b', 'active', $4::jsonb, $5::jsonb, now(), now())
       on conflict (session_id) do update set
         name = excluded.name,
         version_id = excluded.version_id,
         provider = excluded.provider,
         status = excluded.status,
         provider_handle_json = excluded.provider_handle_json,
         metadata_json = excluded.metadata_json,
         updated_at = now()`,
      [
        sessionSandboxId,
        message.sessionId,
        message.versionId,
        JSON.stringify({ sandbox_id: sandboxId, backend_name: "e2b" }),
        JSON.stringify({ role: "flue-runtime", source_object_key: message.sourceObjectKey }),
      ],
    );
  } finally {
    client.release();
  }
}

async function materializeProjectInSandbox(message: ClaimedMessage, sandbox: E2BSandbox): Promise<string> {
  const projectDir = sandboxProjectDir(message.versionId);
  const materializedMarker = `${projectDir}/.dari-materialized`;
  if (await sandbox.files.exists(materializedMarker)) return projectDir;

  const archiveBytes = await readObject(message.sourceBucket, message.sourceObjectKey);
  await validateArchiveBytes(archiveBytes);
  const archivePath = `/tmp/dari-flue-source-${safePathPart(message.versionId)}.tar.gz`;
  await runSandboxShell(sandbox, `rm -rf ${shQuote(projectDir)} && mkdir -p ${shQuote(projectDir)} /tmp`, {
    label: "prepare sandbox project directory",
  });
  await sandbox.files.write(archivePath, bufferToArrayBuffer(archiveBytes));
  await runSandboxShell(sandbox, `tar -xzf ${shQuote(archivePath)} -C ${shQuote(projectDir)} && rm -f ${shQuote(archivePath)}`, {
    label: "extract source bundle",
  });

  if (await sandbox.files.exists(`${projectDir}/.dari-built`)) {
    await assertPrebuiltRuntimeInSandbox(sandbox, projectDir);
    await sandbox.files.write(materializedMarker, new Date().toISOString());
    return projectDir;
  }

  assertSandboxSourceBuildAllowed(message);
  await sandbox.files.write(`${projectDir}/db.ts`, fluePersistenceSource());
  await runSandboxShell(sandbox, defaultBuildCommand(flueConfig(message).buildCommand), {
    cwd: projectDir,
    envs: safeSandboxBuildEnv(),
    label: "build Flue project",
    timeoutMs: getSettings().runTimeoutMs,
  });
  await sandbox.files.write(materializedMarker, new Date().toISOString());
  return projectDir;
}

async function validateArchiveBytes(archiveBytes: Buffer) {
  const settings = getSettings();
  const validationDir = path.join(settings.workDir, "archive-validation");
  await mkdir(validationDir, { recursive: true });
  const archivePath = path.join(validationDir, `${randomUUID()}.tar.gz`);
  await writeFile(archivePath, archiveBytes);
  try {
    await tar.t({ file: archivePath, onentry: (entry) => validateArchiveEntry(entry.path, entry) });
  } finally {
    await rm(archivePath, { force: true });
  }
}

async function assertPrebuiltRuntimeInSandbox(sandbox: E2BSandbox, projectDir: string) {
  if (!(await sandbox.files.exists(`${projectDir}/dist/server.mjs`))) {
    throw new Error("Prebuilt Flue archive is missing dist/server.mjs.");
  }
  const serverInfo = await sandbox.files.getInfo(`${projectDir}/dist/server.mjs`);
  if (serverInfo.type !== FileType.FILE) {
    throw new Error("Prebuilt Flue archive dist/server.mjs is not a file.");
  }
  if (!(await sandbox.files.exists(`${projectDir}/node_modules`))) {
    throw new Error("Prebuilt Flue archive is missing node_modules.");
  }
  const nodeModulesInfo = await sandbox.files.getInfo(`${projectDir}/node_modules`);
  if (nodeModulesInfo.type !== FileType.DIR) {
    throw new Error("Prebuilt Flue archive node_modules is not a directory.");
  }
}

async function materializeStateInSandbox(message: ClaimedMessage, sandbox: E2BSandbox, stateFile: string): Promise<string> {
  await runSandboxShell(sandbox, `mkdir -p ${shQuote(path.posix.dirname(stateFile))}`, { label: "prepare Flue state directory" });
  if (!message.stateBucket || !message.stateObjectKey) {
    await sandbox.files.remove(stateFile).catch(() => undefined);
    return stateFile;
  }
  try {
    await sandbox.files.write(stateFile, bufferToArrayBuffer(await readObject(message.stateBucket, message.stateObjectKey)));
  } catch (error) {
    await sandbox.files.remove(stateFile).catch(() => undefined);
    throw new Error(`Failed to load durable Flue state for session ${message.sessionId}: ${publicError(error).message}`);
  }
  return stateFile;
}

function sandboxStateFile(message: ClaimedMessage): string {
  return `${SANDBOX_WORKSPACE_ROOT}/.dari/state/${safePathPart(message.sessionId)}/flue.sqlite`;
}

export function sandboxStateFileForTests(message: ClaimedMessage): string {
  return sandboxStateFile(message);
}

async function readStateBytesFromSandbox(sandbox: SandboxStateReader, stateFile: string): Promise<Buffer | null> {
  if (!(await sandbox.files.exists(stateFile))) return null;
  return bufferFromSandboxBytes(await sandbox.files.read(stateFile, { format: "bytes" }));
}

function bufferFromSandboxBytes(raw: unknown): Buffer {
  if (raw instanceof ArrayBuffer) return Buffer.from(raw);
  if (ArrayBuffer.isView(raw)) return Buffer.from(raw.buffer, raw.byteOffset, raw.byteLength);
  throw new Error("Sandbox state file did not return bytes.");
}

async function readStateBytesFromSandboxAfterFailure(
  message: ClaimedMessage,
  sandbox: SandboxStateReader,
  stateFile: string,
): Promise<Buffer | null> {
  try {
    return await readStateBytesFromSandbox(sandbox, stateFile);
  } catch (error) {
    console.warn("flue_worker.sandbox_failed_state_capture_failed", {
      messageId: message.messageId,
      sessionId: message.sessionId,
      error,
    });
    return null;
  }
}

async function recordLeaseLossAfterTurn(message: ClaimedMessage) {
  if (await hasCurrentLease(message)) {
    throw new Error(`Refusing to leave message ${message.messageId} incomplete while the worker lease is still current.`);
  }
  console.warn("flue_worker.sandbox_completion_abandoned_after_lease_loss", {
    messageId: message.messageId,
    sessionId: message.sessionId,
    attempt: message.attempt,
  });
}

async function runFlueInSandbox(
  sandbox: E2BSandbox,
  projectDir: string,
  stateFile: string,
  flue: FlueConfig,
  message: ClaimedMessage,
  env: Record<string, string>,
): Promise<{ text: string; result: unknown; events: unknown[] }> {
  const port = sandboxFluePort(message.sessionId);
  const server = await startFlueNodeServerInSandbox(sandbox, projectDir, stateFile, env, port);
  return await runWithBestEffortSandboxShutdown(
    message,
    () => invokeFlueNodeServerInSandbox(sandbox, projectDir, flue, message, port),
    () => stopFlueNodeServerInSandbox(sandbox, server, stateFile),
  );
}

type SandboxFlueServer = {
  pidPath: string;
};

export async function runWithBestEffortSandboxShutdownForTests<T>(
  message: ClaimedMessage,
  runTurn: () => Promise<T>,
  stopServer: () => Promise<void>,
): Promise<T> {
  return await runWithBestEffortSandboxShutdown(message, runTurn, stopServer);
}

async function runWithBestEffortSandboxShutdown<T>(
  message: ClaimedMessage,
  runTurn: () => Promise<T>,
  stopServer: () => Promise<void>,
): Promise<T> {
  try {
    const result = await runTurn();
    await stopSandboxServerBestEffort(message, stopServer);
    return result;
  } catch (turnError) {
    await stopSandboxServerBestEffort(message, stopServer);
    throw turnError;
  }
}

async function stopSandboxServerBestEffort(message: ClaimedMessage, stopServer: () => Promise<void>) {
  try {
    await stopServer();
  } catch (error) {
    console.warn("flue_worker.sandbox_server_shutdown_failed", {
      messageId: message.messageId,
      sessionId: message.sessionId,
      error,
    });
  }
}

async function startFlueNodeServerInSandbox(
  sandbox: E2BSandbox,
  projectDir: string,
  stateFile: string,
  env: Record<string, string>,
  port: number,
): Promise<SandboxFlueServer> {
  const serverDir = `${projectDir}/.dari/server`;
  const pidPath = `${serverDir}/flue.pid`;
  const logPath = `${serverDir}/flue.log`;
  await runSandboxShell(
    sandbox,
    [
      `mkdir -p ${shQuote(serverDir)} /tmp/dari-flue-runtime-home`,
      ...stopFlueNodeServerCommands(pidPath),
      `rm -f ${shQuote(pidPath)} ${shQuote(logPath)}`,
      `nohup node dist/server.mjs > ${shQuote(logPath)} 2>&1 < /dev/null &`,
      `echo $! > ${shQuote(pidPath)}`,
      `for _ in $(seq 1 200); do`,
      `  if ${flueServerReadyProbeCommand(port)}; then exit 0; fi`,
      `  if ! kill -0 "$(cat ${shQuote(pidPath)})" 2>/dev/null; then cat ${shQuote(logPath)}; exit 1; fi`,
      `  sleep 0.1`,
      `done`,
      `cat ${shQuote(logPath)}`,
      `exit 1`,
    ].join("\n"),
    {
      cwd: projectDir,
      envs: flueNodeServerEnv(env, stateFile, port),
      label: "start Flue Node server",
      timeoutMs: Math.min(getSettings().runTimeoutMs, 30_000),
    },
  );
  return { pidPath };
}

export function flueServerReadyProbeCommandForTests(port: number): string {
  return flueServerReadyProbeCommand(port);
}

function flueServerReadyProbeCommand(port: number): string {
  const source = [
    "const net = require('node:net');",
    "const socket = net.connect(Number(process.argv[1]), '127.0.0.1');",
    "const fail = () => process.exit(1);",
    "socket.setTimeout(1000);",
    "socket.once('connect', () => { socket.destroy(); process.exit(0); });",
    "socket.once('error', fail);",
    "socket.once('timeout', () => { socket.destroy(); fail(); });",
  ].join(" ");
  return `node -e ${shQuote(source)} ${port}`;
}

function flueNodeServerEnv(env: Record<string, string>, stateFile: string, port: number): Record<string, string> {
  return {
    PATH: process.env.PATH ?? "/usr/local/bin:/usr/bin:/bin",
    HOME: "/tmp/dari-flue-runtime-home",
    NODE_ENV: "production",
    ...env,
    DARI_FLUE_SQLITE_PATH: stateFile,
    DARI_FLUE_RUNTIME_MODE: "sandbox",
    DARI_WORKSPACE_ROOT: SANDBOX_WORKSPACE_ROOT,
    PORT: String(port),
  };
}

export function flueNodeServerEnvForTests(env: Record<string, string>, stateFile: string, port: number): Record<string, string> {
  return flueNodeServerEnv(env, stateFile, port);
}

async function invokeFlueNodeServerInSandbox(
  sandbox: E2BSandbox,
  projectDir: string,
  flue: FlueConfig,
  message: ClaimedMessage,
  port: number,
): Promise<{ text: string; result: unknown; events: unknown[] }> {
  const clientPath = `${projectDir}/.dari/flue-http-turn.mjs`;
  const requestPath = `/tmp/dari-flue-turn-${safePathPart(message.messageId)}-attempt-${message.attempt}.json`;
  const resultPath = `/tmp/dari-flue-turn-${safePathPart(message.messageId)}-attempt-${message.attempt}-result.json`;
  await sandbox.files.write(clientPath, SANDBOX_HTTP_TURN_CLIENT_SOURCE);
  await sandbox.files.remove(resultPath).catch(() => undefined);
  await sandbox.files.write(
    requestPath,
    JSON.stringify({
      agent: flue.agent,
      instanceId: message.sessionId,
      message: userText(message.parts),
      port,
      session: flue.session,
      timeoutMs: getSettings().runTimeoutMs,
    }),
  );

  const command = `node ${shQuote(clientPath)} ${shQuote(requestPath)} ${shQuote(resultPath)}`;
  const result = await runSandboxShell(sandbox, command, {
    cwd: projectDir,
    label: "invoke Flue Node server",
    timeoutMs: getSettings().runTimeoutMs + 10_000,
    allowFailure: true,
  });
  const payload = await readSandboxJsonResult(sandbox, resultPath, result, "Flue HTTP turn");
  if (payload.ok !== true) {
    const error = objectValue(payload.error);
    throw new Error(stringValue(error?.message) ?? "Flue prompt failed.");
  }
  const events = Array.isArray(payload.events) ? payload.events : [];
  return { text: stringValue(payload.text) ?? resultText(payload.result), result: payload.result, events };
}

async function stopFlueNodeServerInSandbox(sandbox: E2BSandbox, server: SandboxFlueServer, stateFile: string) {
  await runSandboxShell(
    sandbox,
    [
      ...stopFlueNodeServerCommands(server.pidPath),
      `if [ -f ${shQuote(stateFile)} ]; then`,
      `  node --input-type=module -e ${shQuote("import { DatabaseSync } from 'node:sqlite'; const db = new DatabaseSync(process.argv[1]); db.exec('PRAGMA wal_checkpoint(TRUNCATE)'); db.close();")} ${shQuote(stateFile)}`,
      `fi`,
    ].join("\n"),
    { label: "stop Flue Node server", timeoutMs: 30_000 },
  );
}

function stopFlueNodeServerCommands(pidPath: string): string[] {
  return [
    `if [ -f ${shQuote(pidPath)} ]; then`,
    `  pid=$(cat ${shQuote(pidPath)})`,
    `  kill -TERM "$pid" 2>/dev/null || true`,
    `  for _ in $(seq 1 100); do`,
    `    if ! kill -0 "$pid" 2>/dev/null; then break; fi`,
    `    sleep 0.1`,
    `  done`,
    `  kill -KILL "$pid" 2>/dev/null || true`,
    `fi`,
  ];
}

async function readSandboxJsonResult(
  sandbox: E2BSandbox,
  resultPath: string,
  commandResult: SandboxCommandOutput,
  label: string,
): Promise<Record<string, unknown>> {
  if (!(await sandbox.files.exists(resultPath))) {
    if (commandResult.exitCode !== 0 || commandResult.error) {
      throw new Error(commandResult.stderr || commandResult.stdout || commandResult.error || `${label} failed before writing a result.`);
    }
    throw new Error(`${label} did not write a result.`);
  }
  const raw = await sandbox.files.read(resultPath);
  const parsed = JSON.parse(raw);
  const payload = objectValue(parsed);
  if (!payload) throw new Error(`${label} wrote an invalid result.`);
  return payload;
}

function sandboxFluePort(sessionId: string): number {
  let hash = 0;
  for (let index = 0; index < sessionId.length; index += 1) {
    hash = (hash * 31 + sessionId.charCodeAt(index)) % 1000;
  }
  return 3000 + hash;
}

export function sandboxFluePortForTests(sessionId: string): number {
  return sandboxFluePort(sessionId);
}

async function runSandboxShell(
  sandbox: SandboxShell,
  command: string,
  options: { cwd?: string; envs?: Record<string, string>; label: string; timeoutMs?: number; allowFailure?: boolean },
): Promise<SandboxCommandOutput> {
  const timeoutMs = options.timeoutMs ?? getSettings().runTimeoutMs;
  try {
    const result = await sandbox.commands.run(`bash -lc ${shQuote(command)}`, {
      cwd: options.cwd,
      envs: options.envs,
      timeoutMs,
      onStdout: (data) => {
        process.stdout.write(data);
      },
      onStderr: (data) => {
        process.stderr.write(data);
      },
    });
    const output = {
      exitCode: result.exitCode,
      stdout: result.stdout,
      stderr: result.stderr,
      error: result.error,
    };
    if (!options.allowFailure) requireSandboxCommandSuccess(options.label, output);
    return output;
  } catch (error) {
    if (error instanceof CommandExitError) {
      const output = {
        exitCode: error.exitCode,
        stdout: error.stdout,
        stderr: error.stderr,
        error: error.error,
      };
      if (!options.allowFailure) requireSandboxCommandSuccess(options.label, output);
      return output;
    }
    throw new Error(`Sandbox command failed for ${options.label}: ${error instanceof Error ? error.message : String(error)}`);
  }
}

export async function runSandboxShellForTests(
  sandbox: SandboxShell,
  command: string,
  options: { cwd?: string; envs?: Record<string, string>; label: string; timeoutMs?: number; allowFailure?: boolean },
): Promise<SandboxCommandOutput> {
  return await runSandboxShell(sandbox, command, options);
}

function requireSandboxCommandSuccess(label: string, output: SandboxCommandOutput) {
  if (output.exitCode === 0 && !output.error) return;
  throw new Error(
    `Sandbox command failed for ${label}: ${output.stderr || output.stdout || output.error || `exit code ${output.exitCode}`}`,
  );
}

function sandboxProjectDir(versionId: string): string {
  return `${SANDBOX_WORKSPACE_ROOT}/flue-runtime/${safePathPart(versionId)}`;
}

function safePathPart(value: string): string {
  const cleaned = value.replace(/[^A-Za-z0-9_.-]/g, "_");
  if (!cleaned || cleaned === "." || cleaned === "..") return "value";
  return cleaned;
}

function shQuote(value: string): string {
  return `'${value.replace(/'/g, `'\\''`)}'`;
}

function bufferToArrayBuffer(buffer: Buffer): ArrayBuffer {
  return Uint8Array.from(buffer).buffer;
}

function safeSandboxBuildEnv(): Record<string, string> {
  return {
    PATH: process.env.PATH ?? "/usr/local/bin:/usr/bin:/bin",
    HOME: "/tmp/dari-build-home",
    NODE_ENV: "production",
  };
}

function fluePersistenceSource(): string {
  return [
    "import { sqlite } from '@flue/runtime/node';",
    "const path = process.env.DARI_FLUE_SQLITE_PATH;",
    "if (!path) throw new Error('DARI_FLUE_SQLITE_PATH is required.');",
    "export default sqlite(path);",
    "",
  ].join("\n");
}

const SANDBOX_HTTP_TURN_CLIENT_SOURCE = `
import { readFile, writeFile } from "node:fs/promises";

const [requestPath, resultPath] = process.argv.slice(2);
const request = JSON.parse(await readFile(requestPath, "utf8"));
const controller = new AbortController();
const timer = setTimeout(() => controller.abort(new Error("Flue HTTP turn timed out.")), request.timeoutMs);

try {
  const response = await fetch(agentUrl(request), {
    method: "POST",
    headers: { accept: "text/event-stream", "content-type": "application/json" },
    body: JSON.stringify({ message: request.message, session: request.session }),
    signal: controller.signal,
  });
  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("text/event-stream")) {
    const events = await readSseEvents(response.body);
    if (!response.ok) throw new Error(streamErrorMessage(events) || "HTTP " + response.status + ": Flue prompt failed.");
    const streamError = streamErrorMessage(events);
    if (streamError) throw new Error(streamError);
    const result = resultFromEvents(events);
    await writeFile(resultPath, JSON.stringify({ ok: true, result, text: resultText(result), events }));
  } else {
    const raw = await response.text();
    const payload = parseJson(raw);
    if (!response.ok) {
      throw new Error(httpErrorMessage(response.status, payload, raw));
    }
    const result = payload && typeof payload === "object" && "result" in payload ? payload.result : payload;
    await writeFile(resultPath, JSON.stringify({ ok: true, result, text: resultText(result), events: [] }));
  }
} catch (error) {
  await writeFile(resultPath, JSON.stringify({ ok: false, error: publicError(error) }));
  process.exitCode = 1;
} finally {
  clearTimeout(timer);
}

function agentUrl(request) {
  const agent = encodeURIComponent(request.agent);
  const instanceId = encodeURIComponent(request.instanceId);
  return "http://127.0.0.1:" + request.port + "/agents/" + agent + "/" + instanceId;
}

async function readSseEvents(body) {
  if (!body) throw new Error("Flue event stream response did not include a body.");
  const reader = body.getReader();
  const decoder = new TextDecoder();
  const events = [];
  let buffer = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer = consumeSseBlocks(buffer + decoder.decode(value, { stream: true }), events, false);
  }
  buffer = consumeSseBlocks(buffer + decoder.decode(), events, true);
  if (buffer.trim()) processSseBlock(buffer, events);
  return events;
}

function consumeSseBlocks(rawBuffer, events, flush) {
  const normalized = rawBuffer.replace(/\\r\\n/g, "\\n");
  const blocks = normalized.split("\\n\\n");
  const pending = blocks.pop() || "";
  for (const block of blocks) processSseBlock(block, events);
  return flush ? "" : pending;
}

function processSseBlock(block, events) {
  let eventType = "message";
  const dataLines = [];
  for (const line of block.split("\\n")) {
    if (!line || line.startsWith(":")) continue;
    const separator = line.indexOf(":");
    const field = separator === -1 ? line : line.slice(0, separator);
    let value = separator === -1 ? "" : line.slice(separator + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "event") eventType = value || "message";
    if (field === "data") dataLines.push(value);
  }
  if (dataLines.length === 0) return;
  const data = parseJson(dataLines.join("\\n"));
  if (data && typeof data === "object") {
    events.push(typeof data.type === "string" ? data : { type: eventType, ...data });
  } else {
    events.push({ type: eventType, data: dataLines.join("\\n") });
  }
}

function resultFromEvents(events) {
  const turn = findLast(events, (event) => event && event.type === "turn" && event.output);
  const turnText = messageText(turn && turn.output);
  if (turnText) return turnText;
  if (turn && turn.output) return turn.output;

  const messageEnd = findLast(events, (event) => event && event.type === "message_end" && event.message && event.message.role === "assistant");
  const messageEndText = messageText(messageEnd && messageEnd.message);
  if (messageEndText) return messageEndText;

  const agentEnd = findLast(events, (event) => event && event.type === "agent_end" && Array.isArray(event.messages));
  const lastAssistant = agentEnd ? findLast(agentEnd.messages, (message) => message && message.role === "assistant") : null;
  const agentEndText = messageText(lastAssistant);
  if (agentEndText) return agentEndText;

  return "";
}

function findLast(values, predicate) {
  for (let index = values.length - 1; index >= 0; index -= 1) {
    if (predicate(values[index])) return values[index];
  }
  return null;
}

function messageText(message) {
  if (!message || typeof message !== "object") return "";
  if (typeof message.content === "string") return message.content.trim();
  if (!Array.isArray(message.content)) return "";
  return message.content
    .filter((part) => part && typeof part === "object" && part.type === "text" && typeof part.text === "string")
    .map((part) => part.text)
    .join("\\n")
    .trim();
}

function streamErrorMessage(events) {
  const event = events.find((candidate) => candidate && typeof candidate === "object" && candidate.type === "error");
  if (!event) return "";
  if (event.error && typeof event.error === "object" && typeof event.error.message === "string") return event.error.message;
  if (typeof event.message === "string") return event.message;
  return "Flue prompt failed.";
}

function parseJson(raw) {
  if (!raw) return null;
  try {
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

function httpErrorMessage(status, payload, raw) {
  if (payload && typeof payload === "object") {
    if (typeof payload.message === "string") return "HTTP " + status + ": " + payload.message;
    if (payload.error && typeof payload.error === "object" && typeof payload.error.message === "string") {
      return "HTTP " + status + ": " + payload.error.message;
    }
  }
  return "HTTP " + status + ": " + (raw || "Flue prompt failed.");
}

function resultText(result) {
  if (typeof result === "string") return result;
  if (!result || typeof result !== "object") return "";
  if (typeof result.text === "string") return result.text;
  if (Array.isArray(result.content)) {
    return result.content
      .filter((part) => part && typeof part === "object" && part.type === "text" && typeof part.text === "string")
      .map((part) => part.text)
      .join("\\n")
      .trim();
  }
  return JSON.stringify(result);
}

function publicError(error) {
  return {
    type: error instanceof Error ? error.name : "Error",
    message: error instanceof Error ? error.message : String(error),
  };
}
`;

export function sandboxHttpTurnClientSourceForTests(): string {
  return SANDBOX_HTTP_TURN_CLIENT_SOURCE;
}

function loadSettings(): Settings {
  const databaseUrl = process.env.DATABASE_URL ?? buildDatabaseUrl();
  const e2bApiKey = optionalEnv("E2B_API_KEY");
  const executionMode = resolveExecutionMode(optionalEnv("FLUE_WORKER_EXECUTION_MODE"), e2bApiKey);
  if (executionMode === "e2b" && !e2bApiKey) {
    throw new Error("E2B_API_KEY is required when FLUE_WORKER_EXECUTION_MODE=e2b.");
  }
  const leaseSeconds = Number(process.env.FLUE_WORKER_LEASE_SECONDS ?? "3600");
  const runTimeoutMs = Number(process.env.FLUE_WORKER_RUN_TIMEOUT_MS ?? "300000");
  return {
    databaseUrl,
    workerId: process.env.WORKER_ID ?? `flue-worker-${randomUUID()}`,
    pollIntervalMs: Number(process.env.FLUE_WORKER_POLL_INTERVAL_MS ?? "1000"),
    leaseSeconds,
    runTimeoutMs,
    sandboxTimeoutMs: Number(process.env.FLUE_WORKER_SANDBOX_TIMEOUT_MS ?? String(leaseSeconds * 1000)),
    workDir: process.env.FLUE_WORKER_DIR ?? "/tmp/dari-flue-worker",
    sourceStoreBackend: process.env.SOURCE_SNAPSHOT_STORE_BACKEND === "filesystem" ? "filesystem" : "gcs",
    sourceFilesystemRoot: process.env.SOURCE_SNAPSHOT_FILESYSTEM_ROOT ?? "/tmp/agent-host-object-store",
    sourceBucket: requiredEnv("SOURCE_SNAPSHOT_BUCKET"),
    executionMode,
    e2bApiKey,
    e2bTemplate: optionalEnv("FLUE_WORKER_E2B_TEMPLATE"),
    e2bAllowInternetAccess: process.env.FLUE_WORKER_E2B_ALLOW_INTERNET_ACCESS !== "false",
    routingBaseUrl: optionalEnv("DARI_ROUTING_URL"),
    routingInternalToken: optionalEnv("DARI_ROUTING_INTERNAL_TOKEN"),
  };
}

function resolveExecutionMode(raw: string | undefined, e2bApiKey: string | undefined): "local" | "e2b" {
  const value = raw ?? (e2bApiKey ? "e2b" : "local");
  if (value === "local" || value === "e2b") return value;
  throw new Error("FLUE_WORKER_EXECUTION_MODE must be either 'local' or 'e2b'.");
}

function buildDatabaseUrl(): string {
  const host = process.env.DATABASE_HOST ?? "localhost";
  const port = process.env.DATABASE_PORT ?? "5432";
  const database = process.env.DATABASE_NAME ?? "agent_host";
  const user = process.env.DATABASE_USER ?? "agent_host_app";
  const password = process.env.DATABASE_PASSWORD ?? "";
  return `postgres://${encodeURIComponent(user)}:${encodeURIComponent(password)}@${host}:${port}/${database}`;
}

export async function claimNextMessage(): Promise<ClaimedMessage | null> {
  const settings = getSettings();
  const client = await getPool().connect();
  try {
    await client.query("begin");
    const result = await client.query(
      `
      select
        m.id as message_id,
        m.parts,
        m.attempt,
        s.id as session_id,
        s.organization_id,
        s.created_by_user_id,
        s.agent_id,
        s.version_id,
        s.internet_access,
        v.manifest_json,
        coalesce(v.runtime_metadata_json, '{}'::jsonb) as runtime_metadata_json,
        coalesce(ss.bucket, $1) as source_bucket,
        coalesce(nullif(v.source_bundle_key, ''), ss.object_key) as source_object_key,
        rs.state_bucket,
        rs.state_object_key,
        m.status as previous_status
      from messages m
      join sessions s on s.id = m.session_id
      join versions v on v.id = s.version_id
      left join source_snapshots ss on ss.id = v.source_snapshot_id
      left join session_runtime_states rs on rs.session_id = s.id
      where s.status <> 'terminated'
        and (
          jsonb_typeof(coalesce(v.runtime_metadata_json, '{}'::jsonb) #> '{agent_host,flue_runtime}') = 'object'
          or v.manifest_json ->> 'harness' = 'flue'
          or v.manifest_json #>> '{harness,kind}' = 'flue'
        )
        and (
          m.status = 'queued'
          or (m.status = 'running' and m.run_lease_expires_at is not null and m.run_lease_expires_at < now())
        )
        and not exists (
          select 1
          from messages active
          where active.session_id = m.session_id
            and active.id <> m.id
            and active.status = 'running'
        )
      order by m.created_at asc, m.id asc
      limit 1
      for update of m, s skip locked
      `,
      [settings.sourceBucket],
    );
    const row = result.rows[0];
    if (!row) {
      await client.query("commit");
      return null;
    }
    const previousStatus = String(row.previous_status);
    const nextAttempt = previousStatus === "running" ? Number(row.attempt) + 1 : Number(row.attempt);
    const claimed = await client.query(
      `update messages
       set status = 'running',
           attempt = $2,
           run_lease_owner = $3,
           run_lease_expires_at = now() + ($4 || ' seconds')::interval,
           completed_at = null
       where id = $1
         and session_id = $5
         and (
           status = 'queued'
           or (status = 'running' and run_lease_expires_at is not null and run_lease_expires_at < now())
         )`,
      [row.message_id, nextAttempt, settings.workerId, settings.leaseSeconds, row.session_id],
    );
    if (claimed.rowCount !== 1) throw new Error(`message ${row.message_id} was not claimable`);
    await client.query(`update sessions set status = 'running', last_message_status = 'running' where id = $1`, [row.session_id]);
    await appendEvent(client, row.session_id, row.message_id, "message.status_changed", {
      message_id: row.message_id,
      from: previousStatus,
      to: "running",
      attempt: nextAttempt,
    });
    await client.query("commit");
    return {
      messageId: row.message_id,
      sessionId: row.session_id,
      organizationId: row.organization_id,
      userId: row.created_by_user_id,
      agentId: row.agent_id,
      versionId: row.version_id,
      attempt: nextAttempt,
      parts: row.parts ?? [],
      manifest: row.manifest_json ?? {},
      runtimeMetadata: row.runtime_metadata_json ?? {},
      sourceBucket: row.source_bucket,
      sourceObjectKey: row.source_object_key,
      stateBucket: row.state_bucket,
      stateObjectKey: row.state_object_key,
      internetAccess: row.internet_access === true,
    };
  } catch (error) {
    await client.query("rollback").catch(() => undefined);
    throw error;
  } finally {
    client.release();
  }
}

export async function completeMessage(
  message: ClaimedMessage,
  result: MessageCompletion,
): Promise<boolean> {
  return await completeMessageWithStateBytes(message, null, result);
}

export async function completeMessageWithStateBytesForTests(
  message: ClaimedMessage,
  stateBytes: Buffer | null,
  result: MessageCompletion,
): Promise<boolean> {
  return await completeMessageWithStateBytes(message, stateBytes, result);
}

async function completeMessageWithStateBytes(message: ClaimedMessage, stateBytes: Buffer | null, result: MessageCompletion): Promise<boolean> {
  const settings = getSettings();
  const client = await getPool().connect();
  try {
    await client.query("begin");
    const locked = await client.query(
      `select m.status, m.attempt, m.run_lease_owner, s.last_message_id
       from messages m join sessions s on s.id = m.session_id
       where m.id = $1 and m.session_id = $2
       for update of m, s`,
      [message.messageId, message.sessionId],
    );
    const row = locked.rows[0];
    if (!row) throw new Error(`message ${message.messageId} disappeared`);
    if (!isCurrentLease(row, settings.workerId, message.attempt)) {
      await client.query("commit");
      return false;
    }
    if (stateBytes) {
      await persistStateBytesForLockedMessage(client, message, stateBytes);
    }
    const previousStatus = String(row.status);
    const terminalStatus = result.status === "completed" ? "completed" : "failed";
    if (result.text) {
      await appendEvent(client, message.sessionId, message.messageId, "assistant.message_completed", {
        message_id: message.messageId,
        content: [{ type: "text", text: result.text }],
        flue_event_count: result.events.length,
      });
    }
    const completedAt = new Date().toISOString();
    const updated = await client.query(
      `update messages
       set status = $3, output = $4::jsonb, completed_at = now(), run_lease_owner = null, run_lease_expires_at = null
       where id = $1
         and session_id = $2
         and status = 'running'
         and attempt = $5
         and run_lease_owner = $6`,
      [message.messageId, message.sessionId, terminalStatus, JSON.stringify(result.output), message.attempt, settings.workerId],
    );
    if (updated.rowCount !== 1) throw new Error(`message ${message.messageId} lease changed during completion`);
    await appendEvent(client, message.sessionId, message.messageId, "message.status_changed", {
      message_id: message.messageId,
      from: previousStatus,
      to: terminalStatus,
      attempt: message.attempt,
      completed_at: completedAt,
      ...(terminalStatus === "failed" ? { error: (result.output as Record<string, unknown>).error ?? result.output } : {}),
    });
    const pending = await client.query(
      `select 1 from messages where session_id = $1 and status in ('queued', 'running', 'waiting_for_tool') limit 1`,
      [message.sessionId],
    );
    if (pending.rowCount === 0) {
      await client.query(`update sessions set status = 'idle', last_message_status = $2 where id = $1`, [message.sessionId, terminalStatus]);
      await appendEvent(client, message.sessionId, null, "session.status_changed", { from: "running", to: "idle" });
    } else {
      await client.query(`update sessions set last_message_status = $2 where id = $1 and last_message_id = $3`, [
        message.sessionId,
        terminalStatus,
        message.messageId,
      ]);
    }
    await client.query("commit");
    return true;
  } catch (error) {
    await client.query("rollback").catch(() => undefined);
    throw error;
  } finally {
    client.release();
  }
}

async function appendEvent(
  client: PoolClient,
  sessionId: string,
  messageId: string | null,
  eventType: string,
  data: Record<string, unknown>,
) {
  const seq = await client.query(`select coalesce(max(sequence_number), 0) + 1 as next from session_events where session_id = $1`, [
    sessionId,
  ]);
  await client.query(
    `insert into session_events (id, session_id, sequence_number, message_id, event_type, source, actor_type, actor_id, dedup_key, data, created_at)
     values ($1, $2, $3, $4, $5, 'platform', $6, null, null, $7::jsonb, now())`,
    [prefixedId("evt"), sessionId, Number(seq.rows[0].next), messageId, eventType, actorType(eventType), JSON.stringify(data)],
  );
}

function actorType(eventType: string): string {
  if (eventType === "assistant.message_completed") return "assistant";
  if (eventType.startsWith("tool.")) return "tool";
  return "system";
}

function isCurrentLease(row: Record<string, unknown>, workerId: string, attempt: number): boolean {
  return String(row.status) === "running" && Number(row.attempt) === attempt && row.run_lease_owner === workerId;
}

export function flueConfig(message: ClaimedMessage): FlueConfig {
  const agentHost = objectValue(message.runtimeMetadata.agent_host);
  const runtime = objectValue(agentHost?.flue_runtime);
  const modelBackend = objectValue(agentHost?.model_backend);
  const harness = objectValue(message.manifest.harness);
  const manifestFlue = objectValue(harness?.flue) ?? objectValue(message.manifest.flue);
  const agent = stringValue(runtime?.agent) ?? stringValue(manifestFlue?.agent) ?? stringValue(message.manifest.name);
  if (!agent) throw new Error("Flue manifest is missing an agent name.");
  const modelBackendRouterId = routingRouterIdFromModelBackend(modelBackend);
  const runtimeRouterId = stringValue(runtime?.routing_router_id);
  const routingRouterId =
    modelBackendRouterId === undefined ? runtimeRouterId : modelBackendRouterId;
  return {
    agent,
    buildCommand: stringValue(runtime?.build_command) ?? stringValue(manifestFlue?.build_command) ?? undefined,
    routingRouterId: routingRouterId ?? undefined,
    session: stringValue(runtime?.session) ?? "default",
  };
}

function routingRouterIdFromModelBackend(
  modelBackend: Record<string, unknown> | null,
): string | null | undefined {
  if (!modelBackend || modelBackend.kind === undefined) return undefined;
  if (modelBackend.kind === "direct") return null;
  if (modelBackend.kind !== "router") return undefined;
  return stringValue(modelBackend.router_id);
}

async function materializeProject(message: ClaimedMessage): Promise<string> {
  const settings = getSettings();
  const projectDir = path.join(settings.workDir, "versions", message.versionId);
  const prebuiltMarker = path.join(projectDir, ".dari-built");
  const materializedMarker = path.join(projectDir, ".dari-materialized");
  if (await exists(materializedMarker)) return projectDir;
  await rm(projectDir, { recursive: true, force: true });
  await mkdir(projectDir, { recursive: true });
  const archivePath = path.join(projectDir, "source.tar.gz");
  await copyObjectToPath(message.sourceBucket, message.sourceObjectKey, archivePath);
  await tar.x({ file: archivePath, cwd: projectDir, filter: validateArchiveEntry });
  await rm(archivePath, { force: true });
  if (await exists(prebuiltMarker)) {
    await assertPrebuiltRuntime(projectDir);
    await writeFile(materializedMarker, new Date().toISOString());
    return projectDir;
  }
  await injectDariPersistence(projectDir);
  await runCommand(defaultBuildCommand(flueConfig(message).buildCommand), projectDir, safeBuildEnv());
  await writeFile(materializedMarker, new Date().toISOString());
  return projectDir;
}

export async function materializeProjectForTests(message: ClaimedMessage): Promise<string> {
  return await materializeProject(message);
}

async function assertPrebuiltRuntime(projectDir: string) {
  if (!(await exists(path.join(projectDir, "dist", "server.mjs")))) {
    throw new Error("Prebuilt Flue archive is missing dist/server.mjs.");
  }
  const nodeModules = await stat(path.join(projectDir, "node_modules")).catch(() => null);
  if (!nodeModules?.isDirectory()) {
    throw new Error("Prebuilt Flue archive is missing node_modules.");
  }
}

function validateArchiveEntry(entryPath: string, entry: unknown): boolean {
  const normalized = path.posix.normalize(entryPath);
  if (!normalized || normalized === "." || normalized.startsWith("../") || path.posix.isAbsolute(normalized)) {
    throw new Error(`Archive entry ${entryPath} would extract outside the project.`);
  }
  const record = objectValue(entry);
  const type = stringValue(record?.type);
  if (type === "SymbolicLink" || type === "Link") {
    const linkpath = stringValue(record?.linkpath);
    if (!linkpath || path.posix.isAbsolute(linkpath)) {
      throw new Error(`Archive link ${entryPath} points outside the project.`);
    }
    const resolved = path.posix.normalize(path.posix.join(path.posix.dirname(normalized), linkpath));
    if (!resolved || resolved === "." || resolved.startsWith("../") || path.posix.isAbsolute(resolved)) {
      throw new Error(`Archive link ${entryPath} points outside the project.`);
    }
  }
  return true;
}

async function injectDariPersistence(projectDir: string) {
  const source = [
    "import { sqlite } from '@flue/runtime/node';",
    "const path = process.env.DARI_FLUE_SQLITE_PATH;",
    "if (!path) throw new Error('DARI_FLUE_SQLITE_PATH is required.');",
    "export default sqlite(path);",
    "",
  ].join("\n");
  await writeFile(path.join(projectDir, "db.ts"), source);
}

async function materializeState(message: ClaimedMessage): Promise<string> {
  const settings = getSettings();
  const stateDir = path.join(settings.workDir, "state", message.sessionId);
  await mkdir(stateDir, { recursive: true });
  const stateFile = path.join(stateDir, "flue.sqlite");
  if (!message.stateBucket || !message.stateObjectKey) {
    await rm(stateFile, { force: true });
    return stateFile;
  }
  try {
    await writeFile(stateFile, await readObject(message.stateBucket, message.stateObjectKey));
  } catch (error) {
    await rm(stateFile, { force: true });
    throw new Error(`Failed to load durable Flue state for session ${message.sessionId}: ${publicError(error).message}`);
  }
  return stateFile;
}

export async function persistState(message: ClaimedMessage, stateFile: string): Promise<boolean> {
  if (!(await exists(stateFile))) return true;
  return await persistStateBytes(message, await readFile(stateFile));
}

export async function persistStateBytesForTests(message: ClaimedMessage, stateBytes: Buffer): Promise<boolean> {
  return await persistStateBytes(message, stateBytes);
}

async function persistStateBytes(message: ClaimedMessage, stateBytes: Buffer): Promise<boolean> {
  const settings = getSettings();
  const client = await getPool().connect();
  try {
    await client.query("begin");
    const locked = await client.query(
      `select status, attempt, run_lease_owner
       from messages
       where id = $1 and session_id = $2
       for update`,
      [message.messageId, message.sessionId],
    );
    const row = locked.rows[0];
    if (!row) throw new Error(`message ${message.messageId} disappeared`);
    if (!isCurrentLease(row, settings.workerId, message.attempt)) {
      await client.query("commit");
      return false;
    }
    await persistStateBytesForLockedMessage(client, message, stateBytes);
    await client.query("commit");
    return true;
  } catch (error) {
    await client.query("rollback").catch(() => undefined);
    throw error;
  } finally {
    client.release();
  }
}

async function persistStateBytesForLockedMessage(client: PoolClient, message: ClaimedMessage, stateBytes: Buffer): Promise<void> {
  const settings = getSettings();
  const bucket = message.stateBucket ?? settings.sourceBucket;
  const objectKey = stateObjectKeyForAttempt(message);
  await writeObject(bucket, objectKey, stateBytes);
  await client.query(
    `insert into session_runtime_states (session_id, harness_kind, state_bucket, state_object_key, state_schema_version, state_json, updated_at)
     values ($1, 'flue', $2, $3, 1, null, now())
     on conflict (session_id) do update set
       harness_kind = 'flue',
       state_bucket = excluded.state_bucket,
       state_object_key = excluded.state_object_key,
       updated_at = now()`,
    [message.sessionId, bucket, objectKey],
  );
}

async function hasCurrentLease(message: ClaimedMessage): Promise<boolean> {
  const settings = getSettings();
  const client = await getPool().connect();
  try {
    const result = await client.query(
      `select status, attempt, run_lease_owner
       from messages
       where id = $1 and session_id = $2`,
      [message.messageId, message.sessionId],
    );
    const row = result.rows[0];
    return row ? isCurrentLease(row, settings.workerId, message.attempt) : false;
  } finally {
    client.release();
  }
}

function stateObjectKeyForAttempt(message: ClaimedMessage): string {
  return `flue-runtime-states/${message.organizationId}/${message.sessionId}/${message.messageId}-attempt-${message.attempt}.sqlite`;
}

async function runFlue(
  projectDir: string,
  stateFile: string,
  flue: FlueConfig,
  message: ClaimedMessage,
  env: Record<string, string>,
): Promise<{ text: string; result: unknown; events: unknown[]; stop: () => Promise<void> }> {
  const settings = getSettings();
  const child = fork(path.join(projectDir, "dist", "server.mjs"), [], {
    cwd: projectDir,
    env: {
      ...env,
      DARI_FLUE_SQLITE_PATH: stateFile,
      FLUE_INTERNAL_CLI_IPC: "1",
      FLUE_CLI_TARGET: "agent",
      FLUE_CLI_NAME: flue.agent,
      FLUE_CLI_ID: message.sessionId,
    },
    stdio: ["ignore", "pipe", "pipe", "ipc"],
  });
  child.stdout?.on("data", (chunk) => process.stdout.write(chunk));
  child.stderr?.on("data", (chunk) => process.stderr.write(chunk));

  const deadline = Date.now() + settings.runTimeoutMs;
  const events: unknown[] = [];
  try {
    await waitForReady(
      child,
      remainingTimeoutMs(deadline),
      () => requestChildShutdown(child),
      `Flue run timed out after ${settings.runTimeoutMs}ms during startup.`,
    );
    const response = await waitForAgentResult(child, {
      events,
      message: userText(message.parts),
      onTimeout: () => requestChildShutdown(child),
      requestId: message.messageId,
      session: flue.session,
      timeoutMessage: `Flue run timed out after ${settings.runTimeoutMs}ms waiting for a result.`,
      timeoutMs: remainingTimeoutMs(deadline),
    });
    if (child.connected) child.disconnect();
    await waitForExit(child, 10_000);
    return { text: resultText(response.result), result: response.result, events, stop: () => stopChild(child) };
  } catch (error) {
    await stopChild(child);
    throw error;
  }
}

type AgentResultWait = {
  events: unknown[];
  message: string;
  onTimeout: () => void;
  requestId: string;
  session: string;
  timeoutMessage: string;
  timeoutMs: number;
};

async function waitForReady(
  child: ReturnType<typeof fork>,
  timeoutMs: number,
  onTimeout: () => void,
  timeoutMessage: string,
) {
  await withTimeout<void>(timeoutMs, onTimeout, timeoutMessage, (resolve, reject) => {
    const onMessage = (raw: unknown) => {
      const payload = objectValue(raw);
      if (payload?.type === "ready") resolve();
      if (payload?.type === "error") {
        reject(new Error(stringValue(objectValue(payload.error)?.message) ?? "Flue failed to start."));
      }
    };
    const onExit = (code: number | null, signal: NodeJS.Signals | null) => {
      reject(new Error(`Flue exited during startup: code=${code} signal=${signal}`));
    };
    child.on("message", onMessage);
    child.once("exit", onExit);
    return () => {
      child.off("message", onMessage);
      child.off("exit", onExit);
    };
  });
}

async function waitForAgentResult(
  child: ReturnType<typeof fork>,
  args: AgentResultWait,
): Promise<{ result: unknown }> {
  return await withTimeout<{ result: unknown }>(
    args.timeoutMs,
    args.onTimeout,
    args.timeoutMessage,
    (resolve, reject) => {
      const onMessage = (raw: unknown) => {
        const payload = objectValue(raw);
        if (!payload || payload.requestId !== args.requestId) return;
        if (payload.type === "event") args.events.push(payload.event);
        if (payload.type === "result") resolve({ result: payload.result });
        if (payload.type === "error") {
          reject(new Error(stringValue(objectValue(payload.error)?.message) ?? "Flue prompt failed."));
        }
      };
      const onExit = (code: number | null, signal: NodeJS.Signals | null) => {
        reject(new Error(`Flue exited before result: code=${code} signal=${signal}`));
      };
      child.on("message", onMessage);
      child.once("exit", onExit);
      try {
        child.send(
          { version: 1, type: "prompt", requestId: args.requestId, message: args.message, session: args.session },
          (error) => {
            if (error) reject(error);
          },
        );
      } catch (error) {
        reject(error);
      }
      return () => {
        child.off("message", onMessage);
        child.off("exit", onExit);
      };
    },
  );
}

async function stopChild(child: ReturnType<typeof fork>, graceMs = 5_000, killGraceMs = 5_000) {
  if (child.connected) child.disconnect();
  requestChildShutdown(child);
  if (await waitForExit(child, graceMs)) return;
  if (child.exitCode === null && child.signalCode === null) child.kill("SIGKILL");
  await waitForExit(child, killGraceMs);
}

export async function stopChildForTests(child: ReturnType<typeof fork>, graceMs = 5_000, killGraceMs = 5_000) {
  await stopChild(child, graceMs, killGraceMs);
}

async function waitForExit(child: ReturnType<typeof fork>, timeoutMs: number): Promise<boolean> {
  if (child.exitCode !== null || child.signalCode !== null) return true;
  return await new Promise<boolean>((resolve) => {
    let settled = false;
    const finish = (exited: boolean) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      child.off("exit", onExit);
      resolve(exited);
    };
    const onExit = () => finish(true);
    const timer = setTimeout(() => finish(false), timeoutMs);
    child.once("exit", onExit);
  });
}

function remainingTimeoutMs(deadline: number): number {
  return Math.max(1, deadline - Date.now());
}

type TimeoutSetup<T> = (
  resolve: (value: T) => void,
  reject: (error: unknown) => void,
) => (() => void) | void;

export async function withTimeoutForTests<T>(
  timeoutMs: number,
  onTimeout: () => void,
  message: string,
  setup: TimeoutSetup<T>,
): Promise<T> {
  return await withTimeout(timeoutMs, onTimeout, message, setup);
}

async function withTimeout<T>(
  timeoutMs: number,
  onTimeout: () => void,
  message: string,
  setup: TimeoutSetup<T>,
): Promise<T> {
  return await new Promise<T>((resolve, reject) => {
    let cleanup: (() => void) | undefined;
    let settled = false;
    const timer = setTimeout(() => {
      onTimeout();
      finish(new Error(message));
    }, timeoutMs);
    const finish = (error?: unknown, value?: T) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      cleanup?.();
      if (error !== undefined) reject(error);
      else resolve(value as T);
    };
    try {
      cleanup = setup((value) => finish(undefined, value), (error) => finish(error)) ?? undefined;
      if (settled) cleanup?.();
    } catch (error) {
      finish(error);
    }
  });
}

function requestChildShutdown(child: ReturnType<typeof fork>) {
  if (child.exitCode === null && child.signalCode === null && !child.killed) child.kill("SIGTERM");
}

async function runtimeEnv(message: ClaimedMessage, flue: FlueConfig): Promise<Record<string, string>> {
  const settings = getSettings();
  return await buildRuntimeEnv({
    message: {
      sessionId: message.sessionId,
      organizationId: message.organizationId,
      userId: message.userId,
      manifest: message.manifest,
    },
    flue,
    settings: {
      workDir: settings.workDir,
      pathEnv: process.env.PATH,
      routingBaseUrl: settings.routingBaseUrl,
      routingInternalToken: settings.routingInternalToken,
    },
    resolveSecrets: (names) => resolveDeclaredSecrets(message, names),
  });
}

async function resolveDeclaredSecrets(message: ClaimedMessage, names: string[]): Promise<Map<string, string>> {
  const client = await getPool().connect();
  try {
    const found = new Map<string, string>();
    const sessionSecrets = await client.query(
      `select name, ciphertext, kms_key_name from session_secrets where session_id = $1 and name = any($2::text[])`,
      [message.sessionId, names],
    );
    for (const row of sessionSecrets.rows) found.set(row.name, await decrypt(row.ciphertext, row.kms_key_name));
    const unresolved = names.filter((name) => !found.has(name));
    if (unresolved.length > 0) {
      const orgSecrets = await client.query(
        `select name, ciphertext, kms_key_name from organization_credentials
         where organization_id = $1 and deleted_at is null and name = any($2::text[])`,
        [message.organizationId, unresolved],
      );
      for (const row of orgSecrets.rows) found.set(row.name, await decrypt(row.ciphertext, row.kms_key_name));
    }
    return found;
  } finally {
    client.release();
  }
}

async function decrypt(ciphertext: string, keyName: string): Promise<string> {
  if (keyName.startsWith("test-kms://")) {
    return Buffer.from(ciphertext, "base64").toString("utf8");
  }
  const [response] = await getKms().decrypt({ name: keyName, ciphertext: Buffer.from(ciphertext, "base64") });
  return Buffer.from(response.plaintext ?? new Uint8Array()).toString("utf8");
}

async function readObject(bucket: string, objectKey: string): Promise<Buffer> {
  const settings = getSettings();
  if (settings.sourceStoreBackend === "filesystem") {
    return await readFile(safeObjectPath(bucket, objectKey));
  }
  const [data] = await getStorage().bucket(bucket).file(objectKey).download();
  return data;
}

async function copyObjectToPath(bucket: string, objectKey: string, destinationPath: string): Promise<void> {
  const settings = getSettings();
  await mkdir(path.dirname(destinationPath), { recursive: true });
  if (settings.sourceStoreBackend === "filesystem") {
    await copyFile(safeObjectPath(bucket, objectKey), destinationPath);
    return;
  }
  await pipeline(
    getStorage().bucket(bucket).file(objectKey).createReadStream(),
    createWriteStream(destinationPath),
  );
}

async function writeObject(bucket: string, objectKey: string, data: Buffer) {
  const settings = getSettings();
  if (settings.sourceStoreBackend === "filesystem") {
    const target = safeObjectPath(bucket, objectKey);
    await mkdir(path.dirname(target), { recursive: true });
    await writeFile(target, data);
    return;
  }
  await getStorage().bucket(bucket).file(objectKey).save(data, { contentType: "application/octet-stream" });
}

function safeObjectPath(bucket: string, objectKey: string): string {
  const settings = getSettings();
  const root = path.resolve(settings.sourceFilesystemRoot);
  const target = path.resolve(root, bucket, objectKey);
  if (!target.startsWith(root + path.sep)) throw new Error("object path escaped filesystem root");
  return target;
}

function defaultBuildCommand(custom?: string): string {
  if (custom) return custom;
  return [
    "set -eu",
    "if [ ! -x node_modules/.bin/flue ]; then",
    "  if [ -f package-lock.json ]; then npm ci --no-audit --no-fund;",
    "  elif [ -f pnpm-lock.yaml ]; then corepack enable && pnpm install --frozen-lockfile;",
    "  elif [ -f bun.lockb ] || [ -f bun.lock ]; then if command -v bun >/dev/null 2>&1; then bun install --frozen-lockfile; else npm install --no-audit --no-fund; fi;",
    "  else npm install --no-audit --no-fund; fi",
    "fi",
    "./node_modules/.bin/flue build --target node",
  ].join("\n");
}

async function runCommand(command: string, cwd: string, env: Record<string, string>) {
  await new Promise<void>((resolve, reject) => {
    const child = spawn("bash", ["-lc", command], { cwd, env, stdio: "inherit" });
    child.on("exit", (code, signal) => {
      if (code === 0) resolve();
      else reject(new Error(`command failed: code=${code} signal=${signal}`));
    });
    child.on("error", reject);
  });
}

function safeBuildEnv(): Record<string, string> {
  const settings = getSettings();
  return {
    PATH: process.env.PATH ?? "/usr/local/bin:/usr/bin:/bin",
    HOME: path.join(settings.workDir, "build-home"),
    NODE_ENV: "production",
  };
}

function userText(parts: Array<Record<string, unknown>>): string {
  return parts
    .filter((part) => part.type === "text" && typeof part.text === "string")
    .map((part) => String(part.text))
    .join("\n")
    .trim();
}

function resultText(result: unknown): string {
  if (typeof result === "string") return result;
  const value = objectValue(result);
  if (!value) return "";
  if (typeof value.text === "string") return value.text;
  if (Array.isArray(value.content)) {
    return value.content
      .filter((part): part is Record<string, unknown> => Boolean(objectValue(part)))
      .filter((part) => part.type === "text" && typeof part.text === "string")
      .map((part) => String(part.text))
      .join("\n")
      .trim();
  }
  return JSON.stringify(result);
}

function publicError(error: unknown): Record<string, string> {
  return {
    type: error instanceof Error ? error.name : "Error",
    message: error instanceof Error ? error.message : String(error),
  };
}

function objectValue(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : null;
}

function stringValue(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function requiredEnv(name: string): string {
  const value = optionalEnv(name);
  if (!value) throw new Error(`${name} is required`);
  return value;
}

function optionalEnv(name: string): string | undefined {
  const value = process.env[name];
  return typeof value === "string" && value.trim() ? value.trim() : undefined;
}

function prefixedId(prefix: string): string {
  return `${prefix}_${randomUUID().replace(/-/g, "")}`;
}

async function exists(file: string): Promise<boolean> {
  try {
    await stat(file);
    return true;
  } catch {
    return false;
  }
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function isMainModule(): boolean {
  if (!process.argv[1]) return false;
  return fileURLToPath(import.meta.url) === path.resolve(process.argv[1]);
}
