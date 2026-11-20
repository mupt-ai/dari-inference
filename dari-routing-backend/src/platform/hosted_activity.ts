import { SQL } from "bun";
import type { ActivityPlatform, SessionGitEvents } from "@mupt-ai/dari-gateway/activity/http";
import { activityError } from "@mupt-ai/dari-gateway/activity/params";
import { postgresActivityDb } from "@mupt-ai/dari-gateway/activity/sql";
import { internalBackendFetch } from "./internal_backend";

// Activity reads scan many rows; one that runs long is cancelled rather than
// left holding a connection, and its own small pool keeps any of them away
// from the connections inference uses.
const STATEMENT_TIMEOUT_MS = 30_000;
const DEFAULT_POOL_SIZE = 4;

/**
 * Activity on hosted Dari: the gateway's queries over a read-only connection
 * to the control plane's Postgres (`DARI_ACTIVITY_DATABASE_URL`, a role that
 * may only select). The control plane says who a caller is and serves the
 * payloads it retained.
 */
export function hostedActivity(env: Record<string, string | undefined> = process.env): ActivityPlatform {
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
  return {
    db: postgresActivityDb(client),
    saveSessionGitEvents,
    authorize,
    readBlob,
  };
}

async function authorize(request: Request, organizationRef: string): Promise<{ organizationId: string }> {
  const [scheme, token] = (request.headers.get("authorization") ?? "").split(/\s+/, 2);
  const response = await internalBackendFetch("/internal/routing/activity/caller", {
    organization_ref: organizationRef,
    token: scheme?.toLowerCase() === "bearer" && token ? token : "",
  });
  const body = (await response.json().catch(() => null)) as { organization_id?: unknown; detail?: unknown } | null;
  if (!response.ok) {
    throw activityError(response.status, body?.detail ?? "Activity is unavailable.");
  }
  if (typeof body?.organization_id !== "string") {
    throw new Error("The control plane answered an Activity caller without an organization.");
  }
  return { organizationId: body.organization_id };
}

async function saveSessionGitEvents(write: SessionGitEvents): Promise<void> {
  const response = await internalBackendFetch("/internal/routing/activity/git-events/session", {
    organization_id: write.organizationId,
    source_protocol: write.sourceProtocol,
    agent_session_id: write.agentSessionId,
    events: write.events,
  });
  if (!response.ok) throw new Error(`Storing a session's commits failed with status ${response.status}.`);
}

async function readBlob(bucket: string, key: string): Promise<BodyInit | null> {
  const response = await internalBackendFetch("/internal/routing/activity/blobs/read", { bucket, object_key: key });
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(`Activity payload read failed with status ${response.status}.`);
  return await response.arrayBuffer();
}
