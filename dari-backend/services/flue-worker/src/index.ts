import { randomUUID } from "node:crypto";
import { fork, spawn } from "node:child_process";
import { createWriteStream } from "node:fs";
import { copyFile, mkdir, readFile, rm, stat, writeFile } from "node:fs/promises";
import path from "node:path";
import { pipeline } from "node:stream/promises";
import { fileURLToPath } from "node:url";
import { KeyManagementServiceClient } from "@google-cloud/kms";
import { Storage } from "@google-cloud/storage";
import pg from "pg";
import type { Pool as PgPool, PoolClient } from "pg";
import * as tar from "tar";

import { buildRuntimeEnv } from "./runtime-env.js";

const { Pool } = pg;

export type ClaimedMessage = {
  messageId: string;
  sessionId: string;
  organizationId: string;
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
};

export type FlueConfig = {
  agent: string;
  buildCommand?: string;
  routingRouterId?: string;
  session: string;
};

export type Settings = {
  databaseUrl: string;
  workerId: string;
  pollIntervalMs: number;
  leaseSeconds: number;
  runTimeoutMs: number;
  workDir: string;
  sourceStoreBackend: "filesystem" | "gcs";
  sourceFilesystemRoot: string;
  sourceBucket: string;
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

function loadSettings(): Settings {
  const databaseUrl = process.env.DATABASE_URL ?? buildDatabaseUrl();
  return {
    databaseUrl,
    workerId: process.env.WORKER_ID ?? `flue-worker-${randomUUID()}`,
    pollIntervalMs: Number(process.env.FLUE_WORKER_POLL_INTERVAL_MS ?? "1000"),
    leaseSeconds: Number(process.env.FLUE_WORKER_LEASE_SECONDS ?? "3600"),
    runTimeoutMs: Number(process.env.FLUE_WORKER_RUN_TIMEOUT_MS ?? "300000"),
    workDir: process.env.FLUE_WORKER_DIR ?? "/tmp/dari-flue-worker",
    sourceStoreBackend: process.env.SOURCE_SNAPSHOT_STORE_BACKEND === "filesystem" ? "filesystem" : "gcs",
    sourceFilesystemRoot: process.env.SOURCE_SNAPSHOT_FILESYSTEM_ROOT ?? "/tmp/agent-host-object-store",
    sourceBucket: requiredEnv("SOURCE_SNAPSHOT_BUCKET"),
    routingBaseUrl: optionalEnv("DARI_ROUTING_URL"),
    routingInternalToken: optionalEnv("DARI_ROUTING_INTERNAL_TOKEN"),
  };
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
        s.agent_id,
        s.version_id,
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
  result: { status: "completed" | "failed"; output: unknown; text: string | null; events: unknown[] },
): Promise<boolean> {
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
  if (message.stateBucket && message.stateObjectKey) {
    try {
      await writeFile(stateFile, await readObject(message.stateBucket, message.stateObjectKey));
    } catch (error) {
      console.warn("flue_worker.state_download_failed", { sessionId: message.sessionId, error });
    }
  }
  return stateFile;
}

export async function persistState(message: ClaimedMessage, stateFile: string): Promise<boolean> {
  const settings = getSettings();
  if (!(await exists(stateFile))) return true;
  if (!(await hasCurrentLease(message))) return false;

  const bucket = message.stateBucket ?? settings.sourceBucket;
  const objectKey = stateObjectKeyForAttempt(message);
  await writeObject(bucket, objectKey, await readFile(stateFile));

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
    await client.query("commit");
    return true;
  } catch (error) {
    await client.query("rollback").catch(() => undefined);
    throw error;
  } finally {
    client.release();
  }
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
