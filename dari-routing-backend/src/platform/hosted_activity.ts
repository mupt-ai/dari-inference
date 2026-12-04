import { SQL } from "bun";
import type { ActivityPlatform } from "@mupt-ai/dari-gateway/activity/http";
import { activityError } from "@mupt-ai/dari-gateway/activity/params";
import { postgresActivityDb } from "@mupt-ai/dari-gateway/activity/sql";
import { supabaseJwtVerifier, type SupabaseJwtVerifier } from "../auth/supabase_jwt";
import { sharedRoutingDb, type RoutingDb } from "../db/client";
import { objectStore, type ObjectStore } from "../storage/object_store";
import { activityCaller, saveSessionGitEvents } from "../store/activity";
import { ReportError } from "../store/routing_report";
import { ImportRefused, recordImportedRequest } from "../store/routing_requests";
import { routingBlobsFromEnv } from "./hosted_ingest";

type Env = Record<string, string | undefined>;

/** What Activity writes and authenticates through; each opened on first use. */
export type HostedActivityDeps = {
  db?: () => RoutingDb;
  store?: () => ObjectStore;
  verifyJwt?: () => SupabaseJwtVerifier;
  /** Stores one imported request; false when its request ID was stored before. */
  recordImport?: (organizationId: string, userId: string, report: Record<string, unknown>) => Promise<boolean>;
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
 * object store the control plane wrote them to. Imported requests are stored
 * through the same writer pool and request ingest as served ones.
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
      // Compiling a read costs more than the read saves: these scan a few
      // hundred thousand index entries, where JIT's setup is tens of ms.
      jit: "off",
      // Room to hash a week of steps into groups instead of sorting them on disk.
      work_mem: "64MB",
    },
  });
  const db = deps.db ?? sharedRoutingDb;
  const store = deps.store ?? once(() => objectStore(env));
  const verifyJwt = deps.verifyJwt ?? once(() => supabaseJwtVerifier(env));
  const blobs = routingBlobsFromEnv(env);
  const recordImport =
    deps.recordImport ??
    (async (organizationId: string, userId: string, report: Record<string, unknown>) =>
      (await recordImportedRequest(db(), blobs(), { organizationId, userId, report })).created);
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
    async importRequest(caller, report) {
      // The import route admits only an organization admin, whose user ID it passes.
      if (caller.userId === undefined) throw activityError(422, "user_id: Field required");
      try {
        // Stored once per request ID, so a retried import never duplicates.
        return await recordImport(caller.organizationId, caller.userId, report);
      } catch (error) {
        if (error instanceof ReportError) throw activityError(422, error.message);
        if (error instanceof ImportRefused) throw activityError(400, error.message);
        throw error;
      }
    },
  };
}

function once<T>(open: () => T): () => T {
  let value: T | undefined;
  return () => (value ??= open());
}
