import { SQL } from "bun";
import type { ActivityCaller, ActivityPlatform } from "@mupt-ai/dari-gateway/activity/http";
import { activityError } from "@mupt-ai/dari-gateway/activity/params";
import { postgresActivityDb } from "@mupt-ai/dari-gateway/activity/sql";
import { supabaseJwtVerifier, type SupabaseJwtVerifier } from "../auth/supabase_jwt";
import { sharedRoutingDb, type RoutingDb } from "../db/client";
import { objectStore, type ObjectStore } from "../storage/object_store";
import { activityCaller, saveSessionGitEvents } from "../store/activity";
import { internalBackendFetch } from "./internal_backend";

type Env = Record<string, string | undefined>;

/** What Activity writes and authenticates through; each opened on first use. */
export type HostedActivityDeps = {
  db?: () => RoutingDb;
  store?: () => ObjectStore;
  verifyJwt?: () => SupabaseJwtVerifier;
};

// Activity reads scan many rows; one that runs long is cancelled rather than
// left holding a connection, and its own small pool keeps any of them away
// from the connections inference uses.
const STATEMENT_TIMEOUT_MS = 30_000;
const DEFAULT_POOL_SIZE = 4;

/**
 * Activity on hosted Dari: the gateway's queries over a read-only connection
 * to the control plane's Postgres (`DARI_ACTIVITY_DATABASE_URL`, a role that
 * may only select). Callers are authenticated and commits stored over the
 * routing service's own writer pool, and retained payloads are read from the
 * object store the control plane wrote them to. The control plane still
 * stores imported requests, which go through its full request ingest.
 */
export function hostedActivity(env: Env = process.env, deps: HostedActivityDeps = {}): ActivityPlatform {
  const url = env.DARI_ACTIVITY_DATABASE_URL?.trim();
  if (!url) throw new Error("DARI_ACTIVITY_DATABASE_URL is not configured.");
  const client = new SQL({
    url,
    max: Number(env.DARI_ACTIVITY_DATABASE_POOL_SIZE ?? DEFAULT_POOL_SIZE),
    idleTimeout: 60,
    prepare: false,
    connection: {
      statement_timeout: String(STATEMENT_TIMEOUT_MS),
      default_transaction_read_only: "on",
    },
  });
  const db = deps.db ?? sharedRoutingDb;
  const store = deps.store ?? once(() => objectStore(env));
  const verifyJwt = deps.verifyJwt ?? once(() => supabaseJwtVerifier(env));
  return {
    db: postgresActivityDb(client),
    saveSessionGitEvents: (write) => db().run((sql) => saveSessionGitEvents(sql, write)),
    async authorize(request, organizationRef) {
      const [scheme, token] = (request.headers.get("authorization") ?? "").split(/\s+/, 2);
      const bearer = scheme?.toLowerCase() === "bearer" && token ? token : "";
      return await activityCaller(db(), verifyJwt, organizationRef, bearer);
    },
    // Bytes the object store just read, so their buffer is a plain ArrayBuffer.
    readBlob: async (bucket, key) => (await store().read(bucket, key)) as Uint8Array<ArrayBuffer> | null,
    importRequest,
  };
}

function once<T>(open: () => T): () => T {
  let value: T | undefined;
  return () => (value ??= open());
}

// The control plane dedupes on the request ID, so a retried write stores once.
async function importRequest(caller: ActivityCaller, report: Record<string, unknown>): Promise<boolean> {
  const response = await internalBackendFetch(
    "/internal/routing/activity/imports",
    { organization_id: caller.organizationId, user_id: caller.userId, request: report },
    // A turn carries its whole conversation, so it can take far longer than a report.
    { attempts: 2, timeoutMs: 60_000 },
  );
  const body = (await response.json().catch(() => null)) as { created?: unknown; detail?: unknown } | null;
  if (!response.ok) throw activityError(response.status, body?.detail ?? "The import failed.");
  return body?.created === true;
}
