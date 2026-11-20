/**
 * Backfill the git events of agent sessions served before the gateway began
 * reading them (`telemetry/tools/git_events.ts`), from retained requests.
 *
 * A step's retained request holds its context run's whole history, so the
 * last retained step of each context run is read, and every pull request and
 * push in its tool output is filed on that step. ZDR steps retain nothing and
 * are skipped. A step that already has events keeps them, so a run can be
 * repeated. Pass `--before` the release that began reporting events, so a
 * context run that spans it is read from its last step before then.
 *
 *   bun run src/scripts/backfill_git_events.ts --before 2026-11-18T00:00:00Z [--organization org_...]... [--dry-run]
 *
 * Needs DARI_ACTIVITY_DATABASE_URL, DARI_BACKEND_INTERNAL_URL, and
 * DARI_ROUTING_INTERNAL_TOKEN, as the routing service has them.
 */

import { parseArgs } from "node:util";

import type { ActivityDb } from "@mupt-ai/dari-gateway/activity/sql";
import { sql } from "@mupt-ai/dari-gateway/activity/sql";
import type { InteractionRequest } from "@mupt-ai/dari-gateway/interaction/types";
import { allGitEvents, type GitEventReport } from "@mupt-ai/dari-gateway/telemetry/tools/git_events";

import { hostedActivity } from "../platform/hosted_activity";
import { internalBackendFetch } from "../platform/internal_backend";

const CONCURRENCY = 8;

type Step = { id: string; organizationId: string; bucket: string; key: string };

export type BackfillDeps = {
  db: ActivityDb;
  readBlob(bucket: string, key: string): Promise<BodyInit | null>;
  saveGitEvents(organizationId: string, routingRequestId: string, events: GitEventReport[]): Promise<void>;
};

/** The last retained step before `before` of each agent context run, without events yet. */
async function lastSteps(db: ActivityDb, before: string, organizationIds: readonly string[]): Promise<Step[]> {
  const organizations = organizationIds.length === 0 ? sql`true` : sql`r.organization_id in (${organizationIds})`;
  const rows = await db.all(sql`
    select distinct on (r.organization_id, r.source_protocol, r.agent_session_id, coalesce(nullif(r.conversation_id, ''), r.id))
      r.id, r.organization_id, r.blob_bucket, r.request_blob_key
    from routing_requests r
    where ${organizations}
      and r.received_at < ${before}::timestamptz
      and r.agent_session_id is not null
      and r.agent_session_id <> ''
      and not r.zdr
      and r.blob_bucket is not null
      and r.request_blob_key is not null
      and r.request_blob_format = 'interaction_request_v1'
    order by r.organization_id, r.source_protocol, r.agent_session_id, coalesce(nullif(r.conversation_id, ''), r.id),
      r.received_at desc, r.id desc`);
  return rows.map((row) => ({
    id: String(row.id),
    organizationId: String(row.organization_id),
    bucket: String(row.blob_bucket),
    key: String(row.request_blob_key),
  }));
}

/** Read each context run's last retained request and file its git events; returns what it found. */
export async function backfillGitEvents(
  deps: BackfillDeps,
  options: { before: string; organizationIds: readonly string[]; dryRun: boolean; log?: (line: string) => void },
) {
  const steps = await lastSteps(deps.db, options.before, options.organizationIds);
  const found = { steps: steps.length, stepsWithEvents: 0, events: 0, unreadable: 0, pullRequests: new Set<string>() };
  let next = 0;
  const worker = async () => {
    while (next < steps.length) {
      const step = steps[next++]!;
      const body = await deps.readBlob(step.bucket, step.key);
      let request: InteractionRequest;
      try {
        if (body === null) throw new Error("missing");
        request = JSON.parse(await new Response(body).text()) as InteractionRequest;
      } catch {
        found.unreadable += 1;
        continue;
      }
      const events = allGitEvents(request);
      if (events.length === 0) continue;
      found.stepsWithEvents += 1;
      found.events += events.length;
      for (const event of events) {
        if (event.number !== null) found.pullRequests.add(`${event.repository}#${event.number}`);
      }
      if (!options.dryRun) await deps.saveGitEvents(step.organizationId, step.id, events);
      options.log?.(`${step.id}: ${events.length} events`);
    }
  };
  await Promise.all(Array.from({ length: CONCURRENCY }, worker));
  return found;
}

if (import.meta.main) {
  const { values } = parseArgs({
    options: {
      before: { type: "string" },
      organization: { type: "string", multiple: true, default: [] },
      "dry-run": { type: "boolean", default: false },
    },
  });
  if (!values.before || Number.isNaN(Date.parse(values.before))) {
    throw new Error("Pass --before, an ISO time: the release that began reporting git events.");
  }
  const activity = hostedActivity();
  const found = await backfillGitEvents({
    db: activity.db,
    readBlob: activity.readBlob,
    async saveGitEvents(organizationId, routingRequestId, events) {
      const response = await internalBackendFetch("/internal/routing/activity/git-events", {
        organization_id: organizationId,
        routing_request_id: routingRequestId,
        events,
      });
      if (!response.ok) throw new Error(`Saving git events for ${routingRequestId} failed with status ${response.status}.`);
    },
  }, { before: values.before, organizationIds: values.organization, dryRun: values["dry-run"], log: console.log });
  console.log(JSON.stringify({ ...found, pullRequests: found.pullRequests.size }));
  process.exit(0);
}
