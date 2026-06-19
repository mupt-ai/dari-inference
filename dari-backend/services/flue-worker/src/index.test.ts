import assert from "node:assert/strict";
import { fork } from "node:child_process";
import { after, before, beforeEach, describe, test } from "node:test";
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import pg from "pg";
import * as tar from "tar";
import {
  claimNextMessage,
  closeRuntimeForTests,
  completeMessage,
  configureRuntimeForTests,
  flueConfig,
  materializeProjectForTests,
  persistState,
  stopChildForTests,
  withTimeoutForTests,
  type ClaimedMessage,
  type Settings,
} from "./index.js";

const { Pool } = pg;
const databaseUrl = process.env.FLUE_WORKER_TEST_DATABASE_URL ?? process.env.DATABASE_URL;

test("flueConfig reads router backend from canonical model metadata", () => {
  const config = flueConfig(
    flueConfigMessage({
      agent_host: {
        model_backend: { kind: "router", router_id: "rtr_agent" },
        flue_runtime: { agent: "chat" },
      },
    }),
  );

  assert.equal(config.routingRouterId, "rtr_agent");
});

test("flueConfig lets canonical direct backend suppress stale runtime routing", () => {
  const config = flueConfig(
    flueConfigMessage({
      agent_host: {
        model_backend: { kind: "direct" },
        flue_runtime: { agent: "chat", routing_router_id: "rtr_stale" },
      },
    }),
  );

  assert.equal(config.routingRouterId, undefined);
});

test("flue run timeout rejects and invokes cleanup", async () => {
  let timedOut = false;
  let cleanedUp = false;

  await assert.rejects(
    withTimeoutForTests<void>(
      1,
      () => {
        timedOut = true;
      },
      "timed out",
      () => () => {
        cleanedUp = true;
      },
    ),
    /timed out/,
  );
  assert.equal(timedOut, true);
  assert.equal(cleanedUp, true);
});

test("stopChild terminates Flue child processes that ignore graceful shutdown", async () => {
  const workDir = await mkdtemp(path.join(os.tmpdir(), "flue-worker-child-"));
  const scriptPath = path.join(workDir, "stubborn-child.mjs");
  try {
    await writeFile(
      scriptPath,
      [
        "process.on('disconnect', () => {});",
        "process.on('SIGTERM', () => {});",
        "process.send?.({ type: 'ready' });",
        "setInterval(() => {}, 1000);",
        "",
      ].join("\n"),
    );
    const child = fork(scriptPath, [], { stdio: ["ignore", "ignore", "ignore", "ipc"] });
    await new Promise<void>((resolve) => child.once("message", () => resolve()));

    await stopChildForTests(child, 25, 1_000);

    assert.equal(child.signalCode, "SIGKILL");
  } finally {
    await rm(workDir, { recursive: true, force: true });
  }
});

test("materializeProject uses prebuilt runtime archives without rebuilding", async () => {
  const workDir = await mkdtemp(path.join(os.tmpdir(), "flue-worker-prebuilt-"));
  const objectRoot = await mkdtemp(path.join(os.tmpdir(), "flue-worker-objects-"));
  const sourceDir = await mkdtemp(path.join(os.tmpdir(), "flue-worker-source-"));
  try {
    configureRuntimeForTests(testSettings("postgres://user:pass@localhost/db", workDir, objectRoot));
    await writeFile(path.join(sourceDir, "dari.yml"), "name: prebuilt\n");
    await writeFile(path.join(sourceDir, ".dari-built"), "prebuilt\n");
    await mkdir(path.join(sourceDir, "dist"));
    await writeFile(path.join(sourceDir, "dist", "server.mjs"), "export {};\n");
    await mkdir(path.join(sourceDir, "node_modules", "runtime-dep"), { recursive: true });
    await writeFile(path.join(sourceDir, "node_modules", "runtime-dep", "index.js"), "export {};\n");
    const archivePath = path.join(sourceDir, "source.tar.gz");
    await tar.c({ cwd: sourceDir, file: archivePath, gzip: true }, ["dari.yml", ".dari-built", "dist", "node_modules"]);
    const objectPath = path.join(objectRoot, "source-bucket", "runtime.tar.gz");
    await mkdir(path.dirname(objectPath), { recursive: true });
    await writeFile(objectPath, await readFile(archivePath));

    const projectDir = await materializeProjectForTests({
      ...flueConfigMessage({ agent_host: { flue_runtime: { agent: "prebuilt" } } }),
      versionId: "ver_prebuilt",
      sourceObjectKey: "runtime.tar.gz",
    });

    assert.equal(await readFile(path.join(projectDir, "dist", "server.mjs"), "utf8"), "export {};\n");
    await assert.rejects(readFile(path.join(projectDir, "db.ts")), /ENOENT/);
  } finally {
    await closeRuntimeForTests();
    await rm(workDir, { recursive: true, force: true });
    await rm(objectRoot, { recursive: true, force: true });
    await rm(sourceDir, { recursive: true, force: true });
  }
});

test("materializeProject does not cache invalid prebuilt archives", async () => {
  const workDir = await mkdtemp(path.join(os.tmpdir(), "flue-worker-invalid-prebuilt-"));
  const objectRoot = await mkdtemp(path.join(os.tmpdir(), "flue-worker-objects-"));
  const sourceDir = await mkdtemp(path.join(os.tmpdir(), "flue-worker-source-"));
  try {
    configureRuntimeForTests(testSettings("postgres://user:pass@localhost/db", workDir, objectRoot));
    await writeFile(path.join(sourceDir, "dari.yml"), "name: prebuilt\n");
    await writeFile(path.join(sourceDir, ".dari-built"), "prebuilt\n");
    await mkdir(path.join(sourceDir, "dist"));
    await writeFile(path.join(sourceDir, "dist", "server.mjs"), "export {};\n");
    const archivePath = path.join(sourceDir, "source.tar.gz");
    const objectPath = path.join(objectRoot, "source-bucket", "runtime.tar.gz");
    await mkdir(path.dirname(objectPath), { recursive: true });
    await tar.c({ cwd: sourceDir, file: archivePath, gzip: true }, ["dari.yml", ".dari-built", "dist"]);
    await writeFile(objectPath, await readFile(archivePath));

    const message = {
      ...flueConfigMessage({ agent_host: { flue_runtime: { agent: "prebuilt" } } }),
      versionId: "ver_invalid_prebuilt",
      sourceObjectKey: "runtime.tar.gz",
    };
    await assert.rejects(materializeProjectForTests(message), /missing node_modules/);

    await mkdir(path.join(sourceDir, "node_modules", "runtime-dep"), { recursive: true });
    await writeFile(path.join(sourceDir, "node_modules", "runtime-dep", "index.js"), "export {};\n");
    await rm(archivePath, { force: true });
    await tar.c({ cwd: sourceDir, file: archivePath, gzip: true }, ["dari.yml", ".dari-built", "dist", "node_modules"]);
    await writeFile(objectPath, await readFile(archivePath));

    const projectDir = await materializeProjectForTests(message);

    assert.equal(await readFile(path.join(projectDir, "node_modules", "runtime-dep", "index.js"), "utf8"), "export {};\n");
  } finally {
    await closeRuntimeForTests();
    await rm(workDir, { recursive: true, force: true });
    await rm(objectRoot, { recursive: true, force: true });
    await rm(sourceDir, { recursive: true, force: true });
  }
});

function flueConfigMessage(runtimeMetadata: Record<string, unknown>): ClaimedMessage {
  return {
    messageId: "msg_router",
    sessionId: "sess_router",
    organizationId: "org_1",
    agentId: "agent_1",
    versionId: "ver_1",
    attempt: 1,
    parts: [],
    manifest: { name: "chat", harness: { kind: "flue" } },
    runtimeMetadata,
    sourceBucket: "source-bucket",
    sourceObjectKey: "source.tar.gz",
    stateBucket: null,
    stateObjectKey: null,
  };
}

if (!databaseUrl) {
  test("flue-worker DB tests", { skip: "DATABASE_URL or FLUE_WORKER_TEST_DATABASE_URL is required" }, () => undefined);
} else {
  describe("flue worker message protocol", () => {
    let adminPool: pg.Pool;
    let testPool: pg.Pool;
    let schemaName: string;
    let workDir: string;
    let objectRoot: string;
    let createdAtCounter = 0;

    before(async () => {
      schemaName = `flue_worker_test_${process.pid}_${Date.now()}`.toLowerCase();
      workDir = await mkdtemp(path.join(os.tmpdir(), "flue-worker-work-"));
      objectRoot = await mkdtemp(path.join(os.tmpdir(), "flue-worker-objects-"));
      adminPool = new Pool({ connectionString: databaseUrl });
      await adminPool.query(`create schema ${quoteIdent(schemaName)}`);
      testPool = new Pool({ connectionString: databaseUrlWithSearchPath(databaseUrl, schemaName) });
      await createSchema(testPool);
      configureRuntimeForTests(testSettings(databaseUrlWithSearchPath(databaseUrl, schemaName), workDir, objectRoot));
    });

    beforeEach(async () => {
      createdAtCounter = 0;
      await testPool.query(
        `truncate table
          session_events,
          session_runtime_states,
          messages,
          sessions,
          versions,
          source_snapshots,
          session_secrets,
          organization_credentials
        restart identity`,
      );
    });

    after(async () => {
      await closeRuntimeForTests();
      await testPool?.end();
      if (adminPool && schemaName) {
        await adminPool.query(`drop schema if exists ${quoteIdent(schemaName)} cascade`);
        await adminPool.end();
      }
      if (workDir) await rm(workDir, { recursive: true, force: true });
      if (objectRoot) await rm(objectRoot, { recursive: true, force: true });
    });

    test("claims queued Flue messages and completes them", async () => {
      await seedMessage({ messageId: "msg_completed", sessionId: "sess_completed" });

      const claimed = await claimNextMessage();

      assert.equal(claimed?.messageId, "msg_completed");
      assert.equal(claimed?.attempt, 1);
      assert.deepEqual(claimed?.parts, [{ type: "text", text: "hello" }]);
      await assertMessage("msg_completed", {
        status: "running",
        attempt: 1,
        run_lease_owner: "worker-test",
      });

      const completed = await completeMessage(claimed!, {
        status: "completed",
        output: { text: "done" },
        text: "done",
        events: [{ type: "flue.event" }],
      });

      assert.equal(completed, true);
      await assertMessage("msg_completed", {
        status: "completed",
        attempt: 1,
        run_lease_owner: null,
        output: { text: "done" },
      });
      const session = await selectOne(`select status, last_message_status from sessions where id = 'sess_completed'`);
      assert.equal(session.status, "idle");
      assert.equal(session.last_message_status, "completed");
      assert.deepEqual(await eventTypes("sess_completed"), [
        "message.status_changed",
        "assistant.message_completed",
        "message.status_changed",
        "session.status_changed",
      ]);
    });

    test("marks running Flue messages failed through the same lease", async () => {
      await seedMessage({ messageId: "msg_failed", sessionId: "sess_failed" });
      const claimed = await claimNextMessage();
      assert.ok(claimed);

      const completed = await completeMessage(claimed, {
        status: "failed",
        output: { error: { message: "boom" } },
        text: null,
        events: [],
      });

      assert.equal(completed, true);
      await assertMessage("msg_failed", {
        status: "failed",
        attempt: 1,
        run_lease_owner: null,
        output: { error: { message: "boom" } },
      });
      assert.deepEqual(await eventTypes("sess_failed"), [
        "message.status_changed",
        "message.status_changed",
        "session.status_changed",
      ]);
    });

    test("reclaims expired running leases by incrementing the attempt", async () => {
      await seedMessage({
        messageId: "msg_reclaim",
        sessionId: "sess_reclaim",
        status: "running",
        attempt: 1,
        runLeaseOwner: "old-worker",
        runLeaseExpiresAt: new Date(Date.now() - 5 * 60 * 1000).toISOString(),
      });

      const claimed = await claimNextMessage();

      assert.equal(claimed?.messageId, "msg_reclaim");
      assert.equal(claimed?.attempt, 2);
      await assertMessage("msg_reclaim", {
        status: "running",
        attempt: 2,
        run_lease_owner: "worker-test",
      });
      assert.deepEqual(await eventTypes("sess_reclaim"), ["message.status_changed"]);
      const event = await selectOne(`select data from session_events where session_id = 'sess_reclaim'`);
      const data = event.data as Record<string, unknown>;
      assert.equal(data.from, "running");
      assert.equal(data.to, "running");
      assert.equal(data.attempt, 2);
    });

    test("rejects stale completion and state persistence after another worker owns the attempt", async () => {
      await seedMessage({ messageId: "msg_stale", sessionId: "sess_stale" });
      const staleClaim = await claimNextMessage();
      assert.ok(staleClaim);
      const eventCountBeforeStaleFinish = await countEvents("sess_stale");
      await testPool.query(
        `update messages
         set attempt = 2,
             run_lease_owner = 'new-worker',
             run_lease_expires_at = now() + interval '30 minutes',
             output = '{"text":"newer"}'::jsonb
         where id = 'msg_stale'`,
      );

      const stateFile = path.join(workDir, "stale-state.sqlite");
      await writeFile(stateFile, "stale sqlite state");
      assert.equal(await persistState(staleClaim, stateFile), false);
      const states = await testPool.query(`select * from session_runtime_states where session_id = 'sess_stale'`);
      assert.equal(states.rowCount, 0);

      const completed = await completeMessage(staleClaim, {
        status: "completed",
        output: { text: "stale" },
        text: "stale",
        events: [],
      });

      assert.equal(completed, false);
      await assertMessage("msg_stale", {
        status: "running",
        attempt: 2,
        run_lease_owner: "new-worker",
        output: { text: "newer" },
      });
      assert.equal(await countEvents("sess_stale"), eventCountBeforeStaleFinish);
    });

    test("persists state through an attempt-specific object only for the current lease", async () => {
      await seedMessage({ messageId: "msg_state", sessionId: "sess_state" });
      const claimed = await claimNextMessage();
      assert.ok(claimed);
      const stateFile = path.join(workDir, "current-state.sqlite");
      await writeFile(stateFile, "current sqlite state");

      assert.equal(await persistState(claimed, stateFile), true);

      const state = await selectOne(`select harness_kind, state_bucket, state_object_key from session_runtime_states where session_id = 'sess_state'`);
      assert.equal(state.harness_kind, "flue");
      assert.equal(state.state_bucket, "source-bucket");
      assert.equal(state.state_object_key, "flue-runtime-states/org_1/sess_state/msg_state-attempt-1.sqlite");
      const persistedBytes = await readFile(path.join(objectRoot, "source-bucket", state.state_object_key));
      assert.equal(persistedBytes.toString("utf8"), "current sqlite state");
    });

    test("does not claim non-Flue messages", async () => {
      await seedMessage({
        messageId: "msg_pi",
        sessionId: "sess_pi",
        versionId: "ver_pi",
        manifest: { name: "legacy-pi", harness: "pi" },
        runtimeMetadata: { agent_host: { runtime: "pi" } },
      });

      assert.equal(await claimNextMessage(), null);
      await assertMessage("msg_pi", { status: "queued", attempt: 1, run_lease_owner: null });
      assert.equal(await countEvents("sess_pi"), 0);
    });

    test("does not claim a second queued message for a session with a running message", async () => {
      await seedMessage({ messageId: "msg_first", sessionId: "sess_serial", sequenceNumber: 1, lastMessageId: "msg_second" });
      await seedMessage({
        messageId: "msg_second",
        sessionId: "sess_serial",
        sequenceNumber: 2,
        versionId: "ver_flue",
        insertVersion: false,
        insertSession: false,
        lastMessageId: "msg_second",
      });

      const claims = await Promise.all([claimNextMessage(), claimNextMessage()]);
      const claimedIds = claims.filter((claim): claim is ClaimedMessage => claim !== null).map((claim) => claim.messageId);

      assert.deepEqual(claimedIds, ["msg_first"]);
      assert.equal(claims.filter((claim) => claim === null).length, 1);
      const counts = await selectOne(
        `select
           count(*) filter (where status = 'running')::int as running,
           count(*) filter (where status = 'queued')::int as queued
         from messages
         where session_id = 'sess_serial'`,
      );
      assert.equal(counts.running, 1);
      assert.equal(counts.queued, 1);
      await assertMessage("msg_second", { status: "queued", attempt: 1, run_lease_owner: null });
    });

    async function seedMessage(options: {
      messageId: string;
      sessionId: string;
      versionId?: string;
      manifest?: Record<string, unknown>;
      runtimeMetadata?: Record<string, unknown> | null;
      status?: string;
      attempt?: number;
      runLeaseOwner?: string | null;
      runLeaseExpiresAt?: string | null;
      sequenceNumber?: number;
      insertVersion?: boolean;
      insertSession?: boolean;
      lastMessageId?: string;
    }) {
      const versionId = options.versionId ?? "ver_flue";
      const manifest = options.manifest ?? { name: "chat", harness: { kind: "flue" } };
      const runtimeMetadata = options.runtimeMetadata ?? {};
      if (options.insertVersion ?? true) {
        await testPool.query(
          `insert into versions (id, agent_id, source_snapshot_id, manifest_json, source_bundle_key, runtime_metadata_json, created_at)
           values ($1, 'agent_1', null, $2::jsonb, 'source.tar.gz', $3::jsonb, now())`,
          [versionId, JSON.stringify(manifest), JSON.stringify(runtimeMetadata)],
        );
      }
      if (options.insertSession ?? true) {
        await testPool.query(
          `insert into sessions (id, organization_id, agent_id, version_id, status, last_message_id, last_message_status, created_at)
           values ($1, 'org_1', 'agent_1', $2, 'idle', $3, $4, now())`,
          [options.sessionId, versionId, options.lastMessageId ?? options.messageId, options.status ?? "queued"],
        );
      }
      await testPool.query(
        `insert into messages (
           id,
           session_id,
           sequence_number,
           parts,
           metadata,
           status,
           attempt,
           output,
           run_lease_owner,
           run_lease_expires_at,
           created_at,
           completed_at
         )
         values ($1, $2, $3, $4::jsonb, '{}'::jsonb, $5, $6, null, $7, $8, $9, null)`,
        [
          options.messageId,
          options.sessionId,
          options.sequenceNumber ?? 1,
          JSON.stringify([{ type: "text", text: "hello" }]),
          options.status ?? "queued",
          options.attempt ?? 1,
          options.runLeaseOwner ?? null,
          options.runLeaseExpiresAt ?? null,
          nextCreatedAt(),
        ],
      );
    }

    function nextCreatedAt(): string {
      const value = new Date(Date.UTC(2026, 0, 1, 0, 0, createdAtCounter));
      createdAtCounter += 1;
      return value.toISOString();
    }

    async function assertMessage(messageId: string, expected: Record<string, unknown>) {
      const row = await selectOne(`select status, attempt, output, run_lease_owner from messages where id = $1`, [messageId]);
      for (const [key, value] of Object.entries(expected)) {
        assert.deepEqual(row[key], value, key);
      }
    }

    async function eventTypes(sessionId: string): Promise<string[]> {
      const result = await testPool.query(`select event_type from session_events where session_id = $1 order by sequence_number`, [sessionId]);
      return result.rows.map((row) => String(row.event_type));
    }

    async function countEvents(sessionId: string): Promise<number> {
      const row = await selectOne(`select count(*)::int as count from session_events where session_id = $1`, [sessionId]);
      return Number(row.count);
    }

    async function selectOne(sql: string, params: unknown[] = []): Promise<Record<string, unknown>> {
      const result = await testPool.query(sql, params);
      assert.equal(result.rowCount, 1, sql);
      return result.rows[0];
    }
  });
}

function testSettings(databaseUrl: string, workDir: string, objectRoot: string): Settings {
  return {
    databaseUrl,
    workerId: "worker-test",
    pollIntervalMs: 10,
    leaseSeconds: 1800,
    runTimeoutMs: 300000,
    workDir,
    sourceStoreBackend: "filesystem",
    sourceFilesystemRoot: objectRoot,
    sourceBucket: "source-bucket",
  };
}

async function createSchema(pool: pg.Pool) {
  await pool.query(`
    create table source_snapshots (
      id text primary key,
      bucket text,
      object_key text
    );

    create table versions (
      id text primary key,
      agent_id text not null,
      source_snapshot_id text,
      manifest_json jsonb not null,
      source_bundle_key text not null,
      runtime_metadata_json jsonb,
      created_at timestamptz not null default now()
    );

    create table sessions (
      id text primary key,
      organization_id text not null,
      agent_id text not null,
      version_id text not null,
      status text not null,
      last_message_id text,
      last_message_status text,
      created_at timestamptz not null default now()
    );

    create table messages (
      id text primary key,
      session_id text not null,
      sequence_number integer not null,
      parts jsonb not null,
      metadata jsonb,
      status text not null,
      attempt integer not null default 1,
      output jsonb,
      run_lease_owner text,
      run_lease_expires_at timestamptz,
      created_at timestamptz not null default now(),
      completed_at timestamptz
    );
    create unique index uq_messages_session_id_sequence_number on messages (session_id, sequence_number);
    create unique index ux_messages_one_running_per_session on messages (session_id) where status = 'running';

    create table session_events (
      id text primary key,
      session_id text not null,
      sequence_number integer not null,
      message_id text,
      event_type text not null,
      source text not null,
      actor_type text not null,
      actor_id text,
      dedup_key text,
      data jsonb not null,
      created_at timestamptz not null default now()
    );
    create unique index uq_session_events_session_id_sequence_number on session_events (session_id, sequence_number);

    create table session_runtime_states (
      session_id text primary key,
      harness_kind text not null,
      state_bucket text,
      state_object_key text,
      state_schema_version integer not null default 1,
      state_json jsonb,
      updated_at timestamptz not null default now()
    );

    create table session_secrets (
      id text primary key,
      session_id text not null,
      name text not null,
      ciphertext text not null,
      kms_key_name text not null,
      created_at timestamptz not null default now()
    );

    create table organization_credentials (
      id text primary key,
      organization_id text not null,
      name text not null,
      ciphertext text not null,
      kms_key_name text not null,
      deleted_at timestamptz,
      created_at timestamptz not null default now()
    );
  `);
}

function databaseUrlWithSearchPath(rawUrl: string, schemaName: string): string {
  const url = new URL(rawUrl);
  const options = url.searchParams.get("options");
  const searchPath = `-c search_path=${schemaName}`;
  url.searchParams.set("options", options ? `${options} ${searchPath}` : searchPath);
  return url.toString();
}

function quoteIdent(value: string): string {
  assert.match(value, /^[a-z_][a-z0-9_]*$/);
  return `"${value}"`;
}
