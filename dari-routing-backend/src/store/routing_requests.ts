import type { SQL } from "bun";

import { stepSearchText } from "@mupt-ai/dari-gateway/activity/search_text";

import type { RoutingDb } from "../db/client";
import { newId } from "../db/ids";
import type { ObjectStore } from "../storage/object_store";
import {
  parseRoutingRequestReport,
  ReportError,
  type PrefixEntryReport,
  type RoutingRequestReport,
  type SelectorCandidate,
  type UsageReport,
} from "./routing_report";
import { clipOptionalString } from "./text";

// The request log's bounds (routing_log_projection.py, routing_logs.py).
const ROUTING_JSON_COLUMN_MAX_BYTES = 64 * 1024;
const ERROR_MESSAGE_MAX_CHARS = 2000;
const MODEL_NAME_MAX_CHARS = 240;
const REASON_MAX_CHARS = 2000;
const ERROR_CODE_MAX_CHARS = 120;
const CONVERSATION_ID_MAX_CHARS = 64;
const PENDING_LEASE_OUTPUT_TEXT_MAX_CHARS = 20_000;
const REASONING_BUCKET_MAX_CHARS = 32;
const ROUTING_BLOB_CONTENT_TYPE = "application/json";
// Prefix entries are useless for warmth prediction after ~5 minutes and for
// conversation identity after the conversation lookback; older rows, and
// session pins past their retention, are swept on a random fraction of
// ingests so high request volume does not race redundant DELETEs.
const ROUTING_PREFIX_RETENTION_MS = 60 * 60 * 1000;
const SESSION_PIN_RETENTION_MS = 30 * 24 * 60 * 60 * 1000;
export const ROUTING_PREFIX_CLEANUP_PROBABILITY = 0.01;
// One selector decision on a managed router (routing_billing.py). Turns that
// keep a leased or pinned model make no decision and pay nothing.
const ROUTER_DECISION_FEE_USD = "0.01";

/** Where a request's content blobs go: the control plane's routing log bucket. */
export type RoutingBlobs = { store: ObjectStore; bucket: string };

type PreparedReport = { report: RoutingRequestReport; zdr: boolean; isRouter: boolean; modelSwitched: boolean };
type BlobKind = "client_request" | "client_response" | "selector_prompt" | "selector_output";
type BlobKeys = Record<BlobKind, string | null>;

/**
 * Port of `RoutingRequestLogService.record_request`: stores one served
 * request's report (content blobs, the log row, Dari's router fee, its tool,
 * git, and Link rows, and the conversation's prefix state) and returns the
 * row's ID, and whether this call created it. A request ID already stored
 * returns that row instead, so a retried report never duplicates the record or
 * its fee. Throws ReportError for a report the control plane would refuse.
 */
export async function recordRoutingRequest(
  db: RoutingDb,
  blobs: RoutingBlobs,
  payload: unknown,
  cleanupProbability: number = ROUTING_PREFIX_CLEANUP_PROBABILITY,
): Promise<StoredRequest> {
  return await storeRoutingRequest(db, blobs, parseRoutingRequestReport(payload), cleanupProbability);
}

export type StoredRequest = { id: string; created: boolean };

/**
 * A private request (`x-dari-private`): of it only its router fee is kept, so
 * Activity never shows it. Returns the fee's cost event ID, or null when it
 * owes none; a retried report finds the fee it already took.
 */
export async function recordPrivateRequest(db: RoutingDb, payload: unknown): Promise<string | null> {
  const report = parseRoutingRequestReport(payload);
  const fee = routerFeeRow(report);
  if (fee === null) return null;
  return await db.run(async (sql) => {
    const [existing] = (await sql`
      SELECT id FROM cost_events
      WHERE organization_id = ${report.organizationId}
        AND event_kind = 'router_fee'
        AND provider_request_id = ${report.requestId}
      LIMIT 1
    `) as Array<{ id: string }>;
    if (existing !== undefined) return existing.id;
    await sql`INSERT INTO cost_events ${sql(fee)}`;
    return String(fee.id);
  });
}

// How long a connected gateway's decision waits, after its turn finished, for
// hosted's row of the same request before it is dropped: hosted logs a
// request moments after it finishes, so a row still missing by then never came.
const GATEWAY_DECISION_WAIT_MS = 10 * 60_000;

/**
 * A connected gateway's routing decision for a request it handed hosted Dari,
 * which logged it as a named model: the decision, the selector's reason and
 * output, and its latency join hosted's row. Usage, costs, and the fee stay
 * hosted's. "pending" while hosted's row is not stored yet; "dropped" once it
 * never will be, or the row is another organization's.
 */
export async function recordGatewayDecision(
  db: RoutingDb,
  blobs: RoutingBlobs,
  args: { organizationId: string; hostedRequestId: string; payload: unknown; now?: Date },
): Promise<"stored" | "pending" | "dropped"> {
  const report = parseRoutingRequestReport(args.payload);
  const [row] = (await db.run((sql) => sql`
    SELECT id, organization_id, zdr, decision_details FROM routing_requests WHERE request_id = ${args.hostedRequestId}
  `)) as Array<{ id: string; organization_id: string; zdr: boolean; decision_details: unknown }>;
  if (row === undefined) {
    // From when the turn finished: hosted logs it only then, however long it ran.
    const age = (args.now ?? new Date()).getTime() - Date.parse(report.completedAt ?? report.receivedAt);
    return age > GATEWAY_DECISION_WAIT_MS ? "dropped" : "pending";
  }
  if (row.organization_id !== args.organizationId) return "dropped";
  // Usage and attempts are hosted's own; only the decision itself joins.
  const { provider_attempts: _attempts, ...decision } = (report.decisionDetails ?? {}) as Record<string, unknown>;
  const hosted = typeof row.decision_details === "object" && row.decision_details !== null ? row.decision_details : {};
  const details = { ...hosted, ...decision };
  const selector = report.selector;
  const outputText = row.zdr ? null : selector?.outputText ?? null;
  const objectKey = outputText === null ? null : `routing/${organizationPathPart(args.organizationId)}/${row.id}/selector_output.json`;
  if (objectKey !== null) {
    await blobs.store.write(blobs.bucket, objectKey, ROUTING_BLOB_CONTENT_TYPE, new TextEncoder().encode(outputText!));
  }
  const update: Record<string, unknown> = {
    decision_details: boundedJson(details),
    selector_latency_ms: report.selectorLatencyMs,
  };
  if (selector !== null) {
    update.selector_model = clipOptionalString(selector.selectorModel, MODEL_NAME_MAX_CHARS);
    update.selector_candidate_models = boundedJson(selector.candidateModels.map(storedCandidate));
    update.selector_previous_model = clipOptionalString(selector.previousModel, MODEL_NAME_MAX_CHARS);
    if (!row.zdr) update.selector_reason = clipOptionalString(selector.reason, REASON_MAX_CHARS);
  }
  if (objectKey !== null) {
    update.selector_output_blob_key = objectKey;
    update.blob_bucket = blobs.bucket;
  }
  await db.run((sql) => sql`UPDATE routing_requests SET ${sql(update)} WHERE id = ${row.id}`);
  return "stored";
}

// The router `dari traces import` files a local agent's past requests under.
// Its client key makes it one per organization; the underscore is outside the
// pattern router create/update accept, so no user router can claim it.
const IMPORTED_ROUTER_NAME = "Imported";
const IMPORTED_ROUTER_CLIENT_KEY = "dari_imported";

/** An import for an organization or user that does not exist. */
export class ImportRefused extends Error {}

/**
 * Port of `record_imported_request`: store a request an agent made outside
 * Dari under the organization's Imported router, created by `userId` when
 * there is none. Dari neither routed nor served it, so it keeps token counts
 * only: no selector, billing facts, or costs, which leaves no fee to take and
 * Activity no spend. `created` is false when its request ID was stored.
 */
export async function recordImportedRequest(
  db: RoutingDb,
  blobs: RoutingBlobs,
  args: { organizationId: string; userId: string; report: Record<string, unknown> },
): Promise<{ id: string; created: boolean }> {
  const routerId = await db.run((sql) => importedRouterId(sql, args.organizationId, args.userId));
  const reported = parseRoutingRequestReport({
    ...args.report,
    organization_id: args.organizationId,
    router_id: routerId,
    selector: null,
    billing_terminal_outcome: null,
    billing_provider_attempts: null,
    prefix_entry: null,
    touched_prefix_hash: null,
    link: null,
  });
  const usage = reported.providerCall?.usage ?? null;
  const report: RoutingRequestReport =
    reported.providerCall === null || usage === null
      ? reported
      : {
          ...reported,
          providerCall: {
            ...reported.providerCall,
            usage: {
              ...usage,
              inputCostUsd: null,
              cacheReadCostUsd: null,
              cacheWriteCostUsd: null,
              outputCostUsd: null,
              totalCostUsd: null,
              pricingKnown: false,
            },
          },
        };
  return await storeRoutingRequest(db, blobs, report, ROUTING_PREFIX_CLEANUP_PROBABILITY);
}

/** The organization's Imported router, created when it has none. It enables no models, so it serves none. */
async function importedRouterId(sql: SQL, organizationId: string, userId: string): Promise<string> {
  const existing = async () => {
    const [row] = (await sql`
      SELECT id FROM model_routers
      WHERE organization_id = ${organizationId} AND client_key = ${IMPORTED_ROUTER_CLIENT_KEY} AND deleted_at IS NULL
    `) as Array<{ id: string }>;
    return row?.id ?? null;
  };
  const found = await existing();
  if (found !== null) return found;
  try {
    await sql`
      INSERT INTO model_routers (id, organization_id, name, client_key, provider_names, created_by_user_id)
      VALUES (${newId("rtr")}, ${organizationId}, ${IMPORTED_ROUTER_NAME}, ${IMPORTED_ROUTER_CLIENT_KEY}, '[]', ${userId})
    `;
  } catch (error) {
    // A concurrent import created it, or the organization or user does not exist.
    if (!isIntegrityError(error)) throw error;
  }
  const created = await existing();
  if (created === null) throw new ImportRefused("Organization or user does not exist.");
  return created;
}

async function storeRoutingRequest(
  db: RoutingDb,
  blobs: RoutingBlobs,
  reported: RoutingRequestReport,
  cleanupProbability: number,
): Promise<{ id: string; created: boolean }> {
  // Reads first, on a connection released before any blob upload so a slow
  // upload never holds one inference needs.
  const prepared = await db.run(async (sql): Promise<string | PreparedReport> => {
    const existing = await existingRequestId(sql, reported.requestId);
    if (existing !== null) return existing;
    const route = await requireRouteInOrganization(sql, reported);
    // A router toggled to ZDR (or a Link grant to not saving history) after
    // this request resolved but before its report landed must not have
    // content persisted; the stricter of the snapshot and the current
    // setting wins.
    const zdr =
      reported.zdr ||
      route.zdr ||
      (reported.link !== null && !(await linkGrantSavesHistory(sql, reported.link.grantId)));
    const report = zdr ? zdrScrubbed(reported) : reported;
    return { report, zdr, isRouter: route.isRouter, modelSwitched: await modelSwitched(sql, report) };
  });
  if (typeof prepared === "string") return { id: prepared, created: false };
  const { report, zdr, isRouter, modelSwitched: switched } = prepared;

  const requestPk = newId("rreq");
  const blobKeys = await writeBlobs(blobs, report, requestPk);
  try {
    const id = await db.run((sql) =>
      sql.begin(async (tx) => {
        const [inserted] = await tx`
          INSERT INTO routing_requests ${tx(requestRow(report, { zdr, isRouter, requestPk, blobKeys, bucket: blobs.bucket, modelSwitched: switched }))}
          ON CONFLICT (request_id) DO NOTHING RETURNING id
        `;
        if (!inserted) {
          // The conflicting insert has committed. A separate SELECT sees it
          // under READ COMMITTED, without aborting this transaction.
          const existing = await existingRequestId(tx, report.requestId);
          if (existing === null) throw new Error("Conflicting routing request disappeared.");
          return existing;
        }
        // The fee is taken in the request row's transaction, so a replayed
        // report can never charge it twice.
        const fee = routerFeeRow(report);
        if (fee !== null) await tx`INSERT INTO cost_events ${tx(fee)}`;
        const searchText = zdr ? null : stepSearchText(report.clientRequestJson, report.clientRequestFormat);
        if (searchText !== null) {
          await tx`INSERT INTO routing_request_texts ${tx({
            routing_request_id: requestPk,
            organization_id: report.organizationId,
            text: searchText,
          })}`;
        }
        if (report.toolSkillEvents.length > 0) {
          await tx`INSERT INTO routing_tool_skill_events ${tx(
            report.toolSkillEvents.map((event) => ({
              id: newId("rtse"),
              routing_request_id: requestPk,
              event_type: event.eventType,
              tool_call_id: event.toolCallId,
              exchange_context_hash: event.exchangeContextHash,
              capability_id: event.capabilityId,
              observed_name: event.observedName,
              skill_version: event.skillVersion,
              evidence_source: event.evidenceSource,
              ordinal: event.ordinal,
            })),
          )}`;
        }
        if (report.toolResultObservations.length > 0) {
          await tx`INSERT INTO routing_tool_result_observations ${tx(
            report.toolResultObservations.map((observation) => ({
              id: newId("rtro"),
              routing_request_id: requestPk,
              tool_call_id: observation.toolCallId,
              exchange_context_hash: observation.exchangeContextHash,
              ordinal: observation.ordinal,
            })),
          )}`;
        }
        if (report.link !== null) {
          const usage = report.providerCall?.usage ?? null;
          await tx`INSERT INTO link_usage ${tx({
            routing_request_id: requestPk,
            grant_id: report.link.grantId,
            received_at: report.receivedAt,
            model: clipOptionalString(report.selectedModel, MODEL_NAME_MAX_CHARS),
            thinking: report.link.thinking,
            tags: JSON.stringify(report.link.tags),
            input_tokens: usage?.inputTokens || 0,
            output_tokens: usage?.outputTokens || 0,
            cache_read_tokens: usage?.cacheReadTokens || 0,
            cache_write_tokens: usage?.cacheWriteTokens || 0,
            cost_usd: report.link.costUsd,
            credential_id: report.link.credentialId,
          })}`;
        }
        // Only a session's git events link it to pull requests.
        if (report.gitEvents.length > 0 && report.agentSessionId && report.sourceProtocol) {
          await tx`INSERT INTO routing_git_events ${tx(
            report.gitEvents.map((event) => ({
              id: newId("rge"),
              organization_id: report.organizationId,
              routing_request_id: requestPk,
              source_protocol: report.sourceProtocol,
              agent_session_id: report.agentSessionId,
              occurred_at: report.receivedAt,
              ordinal: event.ordinal,
              kind: event.kind,
              repository: event.repository,
              number: event.number,
              title: event.title,
              branch: event.branch,
              commit_sha: event.commitSha,
            })),
          )}`;
        }
        await applyPrefixState(tx, {
          routerId: report.routerId,
          receivedAt: report.receivedAt,
          prefixEntry: report.prefixEntry,
          touchedPrefixHash: report.touchedPrefixHash,
          cleanupProbability,
        });
        return requestPk;
      }),
    );
    if (id !== requestPk) await deleteBlobs(blobs, blobKeys);
    return { id, created: id === requestPk };
  } catch (error) {
    // A row that never commits must not leave its blobs behind.
    await deleteBlobs(blobs, blobKeys);
    throw error;
  }
}

function isIntegrityError(error: unknown): boolean {
  const code = (error as { errno?: unknown } | null)?.errno;
  return typeof code === "string" && code.startsWith("23");
}

async function existingRequestId(sql: SQL, requestId: string): Promise<string | null> {
  const [row] = (await sql`SELECT id FROM routing_requests WHERE request_id = ${requestId}`) as Array<{ id: string }>;
  return row?.id ?? null;
}

/**
 * Refuse a report whose organization and router (or Dari Link grant, whose
 * requests run under the grant's ID) do not belong together, or whose key is
 * another organization's. Soft-deleted routers and revoked grants are still
 * accepted: a request served moments before legitimately reports after.
 */
async function requireRouteInOrganization(
  sql: SQL,
  report: RoutingRequestReport,
): Promise<{ isRouter: boolean; zdr: boolean }> {
  const [router] = (await sql`
    SELECT organization_id, zdr FROM model_routers WHERE id = ${report.routerId}
  `) as Array<{ organization_id: string; zdr: boolean }>;
  let route: { isRouter: boolean; zdr: boolean } | null = null;
  if (router !== undefined) {
    if (router.organization_id === report.organizationId) route = { isRouter: true, zdr: router.zdr };
  } else {
    const [grant] = (await sql`
      SELECT organization_id, save_history FROM link_grants WHERE id = ${report.routerId}
    `) as Array<{ organization_id: string; save_history: boolean }>;
    if (grant !== undefined && grant.organization_id === report.organizationId) {
      route = { isRouter: false, zdr: !grant.save_history };
    }
  }
  if (route === null) throw new ReportError("Router does not exist or does not belong to the organization.");
  if (report.apiKeyId !== null) {
    const [key] = (await sql`
      SELECT organization_id FROM organization_api_keys WHERE id = ${report.apiKeyId}
    `) as Array<{ organization_id: string }>;
    if (key === undefined || key.organization_id !== report.organizationId) {
      throw new ReportError("API key does not exist or does not belong to the organization.");
    }
  }
  return route;
}

async function linkGrantSavesHistory(sql: SQL, grantId: string): Promise<boolean> {
  const [grant] = (await sql`SELECT save_history FROM link_grants WHERE id = ${grantId}`) as Array<{ save_history: boolean }>;
  return grant?.save_history === true;
}

/** The single ZDR enforcement point: a ZDR request stores no content. */
function zdrScrubbed(report: RoutingRequestReport): RoutingRequestReport {
  return {
    ...report,
    errorMessage: null,
    clientRequestJson: null,
    clientRequestFormat: null,
    clientResponseJson: null,
    selector: report.selector === null ? null : { ...report.selector, reason: null, promptJson: null, outputText: null },
    prefixEntry:
      report.prefixEntry === null
        ? null
        : { ...report.prefixEntry, reason: null, pendingLeaseReason: null, pendingLeaseOutputText: null },
    toolSkillEvents: [],
    toolResultObservations: [],
    gitEvents: [],
  };
}

/**
 * Whether this step's model differs from the previous stored step's in the
 * same context run: organization, conversation, protocol, router, key, and
 * attributed user. Steps that land out of order can compare against the
 * wrong neighbour; the conversation page recomputes from the final order.
 */
async function modelSwitched(sql: SQL, report: RoutingRequestReport): Promise<boolean> {
  const model = clipOptionalString(report.selectedModel, MODEL_NAME_MAX_CHARS);
  const conversationId = clipOptionalString(report.conversationId, CONVERSATION_ID_MAX_CHARS);
  if (model === null || !conversationId) return false;
  const [previous] = (await sql`
    SELECT selected_model FROM routing_requests
    WHERE organization_id = ${report.organizationId}
      AND conversation_id = ${conversationId}
      AND source_protocol IS NOT DISTINCT FROM ${report.sourceProtocol}
      AND router_id IS NOT DISTINCT FROM ${report.routerId}
      AND api_key_id IS NOT DISTINCT FROM ${report.apiKeyId}
      AND attributed_user_id IS NOT DISTINCT FROM ${report.attributedUserId}
      AND selected_model IS NOT NULL
      AND received_at <= ${report.receivedAt}::timestamptz
    ORDER BY received_at DESC, id DESC
    LIMIT 1
  `) as Array<{ selected_model: string }>;
  return previous !== undefined && previous.selected_model !== model;
}

async function writeBlobs(blobs: RoutingBlobs, report: RoutingRequestReport, requestPk: string): Promise<BlobKeys> {
  const texts: Record<BlobKind, string | null> = {
    client_request: report.clientRequestJson,
    client_response: report.clientResponseJson,
    selector_prompt: report.selector?.promptJson ?? null,
    selector_output: report.selector?.outputText ?? null,
  };
  const keys: BlobKeys = { client_request: null, client_response: null, selector_prompt: null, selector_output: null };
  const writes = await Promise.allSettled(
    (Object.entries(texts) as Array<[BlobKind, string | null]>).map(async ([kind, text]) => {
      if (text === null) return;
      const objectKey = `routing/${organizationPathPart(report.organizationId)}/${requestPk}/${kind}.json`;
      await blobs.store.write(blobs.bucket, objectKey, ROUTING_BLOB_CONTENT_TYPE, new TextEncoder().encode(text));
      keys[kind] = objectKey;
    }),
  );
  const failed = writes.find((write) => write.status === "rejected");
  if (failed) {
    // No row will own the blobs that did land.
    await deleteBlobs(blobs, keys);
    throw failed.reason;
  }
  return keys;
}

/** `normalize_non_empty_path_part`: one safe, non-empty object key segment. */
function organizationPathPart(organizationId: string): string {
  const normalized = organizationId.trim();
  if (!normalized) throw new ReportError("organization_id must be non-empty.");
  if (normalized.startsWith("/") || normalized.split("/").some((part) => part === "" || part === "." || part === "..")) {
    throw new ReportError(`Invalid organization_id ${JSON.stringify(organizationId)}.`);
  }
  return normalized;
}

async function deleteBlobs(blobs: RoutingBlobs, keys: BlobKeys): Promise<void> {
  for (const key of Object.values(keys)) {
    if (key === null) continue;
    // Cleanup must never mask the ingest failure.
    await blobs.store.delete(blobs.bucket, key).catch(() => undefined);
  }
}

/**
 * A free-form JSON column's value, or a truncation marker when it would
 * exceed the column bound, serialized for a `jsonb` parameter. Absent is the
 * JSON `null` these columns have always held (SQLAlchemy's JSON default),
 * not SQL NULL.
 */
function boundedJson(value: unknown): string {
  if (value === null || value === undefined) return "null";
  const encoded = JSON.stringify(value);
  const size = Buffer.byteLength(encoded, "utf8");
  return size > ROUTING_JSON_COLUMN_MAX_BYTES ? JSON.stringify({ _truncated: true, size_bytes: size }) : encoded;
}

/**
 * How the control plane stored a selector candidate: model-only entries as
 * given, and model/thinking pairs as the text Python's `json.dumps(...,
 * default=str)` made of the Pydantic object (`model='…' thinking_level='…'`).
 * Kept so rows read the same whichever service wrote them.
 */
function storedCandidate(candidate: SelectorCandidate): string {
  if (typeof candidate === "string") return candidate;
  return `model=${pythonRepr(candidate.model)} thinking_level=${pythonRepr(candidate.thinking_level)}`;
}

function pythonRepr(value: string): string {
  const quote = value.includes("'") && !value.includes('"') ? '"' : "'";
  const escaped = value.replace(/[\\\n\r\t\x00-\x1f\x7f]|['"]/g, (character) => {
    if (character === "\\") return "\\\\";
    if (character === "\n") return "\\n";
    if (character === "\r") return "\\r";
    if (character === "\t") return "\\t";
    if (character === "'" || character === '"') return character === quote ? `\\${character}` : character;
    return `\\x${character.charCodeAt(0).toString(16).padStart(2, "0")}`;
  });
  return `${quote}${escaped}${quote}`;
}

function usageColumns(prefix: "selector" | "provider", usage: UsageReport | null): Record<string, unknown> {
  return {
    [`${prefix}_input_tokens`]: usage?.inputTokens ?? null,
    [`${prefix}_cache_read_tokens`]: usage?.cacheReadTokens ?? null,
    [`${prefix}_cache_write_tokens`]: usage?.cacheWriteTokens ?? null,
    [`${prefix}_output_tokens`]: usage?.outputTokens ?? null,
    [`${prefix}_input_cost_usd`]: usage?.inputCostUsd ?? null,
    [`${prefix}_cache_read_cost_usd`]: usage?.cacheReadCostUsd ?? null,
    [`${prefix}_cache_write_cost_usd`]: usage?.cacheWriteCostUsd ?? null,
    [`${prefix}_output_cost_usd`]: usage?.outputCostUsd ?? null,
    [`${prefix}_total_cost_usd`]: usage?.totalCostUsd ?? null,
    [`${prefix}_pricing_known`]: usage?.pricingKnown ?? null,
  };
}

function selectedReasoningEffort(details: unknown): string | null {
  if (details === null || typeof details !== "object" || Array.isArray(details)) return null;
  const effort = (details as Record<string, unknown>).selected_reasoning_effort;
  return typeof effort === "string" ? effort : null;
}

/** `build_request_row`: the bounded `routing_requests` row. */
function requestRow(
  report: RoutingRequestReport,
  args: { zdr: boolean; isRouter: boolean; requestPk: string; blobKeys: BlobKeys; bucket: string; modelSwitched: boolean },
): Record<string, unknown> {
  const selector = report.selector;
  const callUsage = report.providerCall?.usage ?? null;
  const wroteBlobs = Object.values(args.blobKeys).some((key) => key !== null);
  return {
    id: args.requestPk,
    organization_id: report.organizationId,
    // A Dari Link grant's request ran apart from any router.
    router_id: args.isRouter ? report.routerId : null,
    api_key_id: report.apiKeyId,
    attributed_user_id: report.attributedUserId,
    request_id: report.requestId,
    billing_terminal_outcome: report.billingTerminalOutcome,
    billing_provider_attempts:
      report.billingProviderAttempts === null ? null : JSON.stringify(report.billingProviderAttempts),
    client_request_id: report.clientRequestId,
    source_protocol: report.sourceProtocol,
    request_kind: report.requestKind,
    conversation_id: clipOptionalString(report.conversationId, CONVERSATION_ID_MAX_CHARS),
    agent_session_id: clipOptionalString(report.agentSessionId, CONVERSATION_ID_MAX_CHARS),
    prefix_match_depth: report.prefixMatchDepth,
    prefix_warm_tokens: report.prefixWarmTokens,
    prefix_hash: report.prefixEntry?.prefixHash ?? null,
    stream: report.stream,
    zdr: args.zdr,
    status: report.status,
    error_code: clipOptionalString(report.errorCode, ERROR_CODE_MAX_CHARS),
    // Provider errors can echo request content; ZDR retains the code only.
    // Secret scrubbing happens reporter-side.
    error_message: clipOptionalString(report.errorMessage, ERROR_MESSAGE_MAX_CHARS),
    message_count: report.messageCount,
    has_tools: report.hasTools,
    // Still NOT NULL while revisions that write it drain; nothing reads it.
    instructions_present: false,
    request_metadata: boundedJson(report.requestMetadata),
    model_switched: args.modelSwitched,
    selected_model: clipOptionalString(report.selectedModel, MODEL_NAME_MAX_CHARS),
    selected_provider: report.selectedProvider,
    // Its own column, so Activity's aggregates read it from an index instead
    // of every row's decision_details.
    selected_reasoning_effort: selectedReasoningEffort(report.decisionDetails),
    provider_key_source: report.providerKeySource,
    blob_bucket: wroteBlobs ? args.bucket : null,
    request_blob_key: args.blobKeys.client_request,
    request_blob_format: args.blobKeys.client_request === null ? null : report.clientRequestFormat,
    response_blob_key: args.blobKeys.client_response,
    selector_prompt_blob_key: args.blobKeys.selector_prompt,
    selector_output_blob_key: args.blobKeys.selector_output,
    selector_model: selector === null ? null : clipOptionalString(selector.selectorModel, MODEL_NAME_MAX_CHARS),
    selector_candidate_models: boundedJson(selector?.candidateModels.map(storedCandidate)),
    selector_evals: boundedJson(selector?.evals.map(({ id, name }) => ({ id, name }))),
    selector_cost_estimates: boundedJson(selector?.costEstimates),
    selector_previous_model: selector === null ? null : clipOptionalString(selector.previousModel, MODEL_NAME_MAX_CHARS),
    selector_reason: selector === null ? null : clipOptionalString(selector.reason, REASON_MAX_CHARS),
    ...usageColumns("selector", selector?.usage ?? null),
    decision_details: boundedJson(report.decisionDetails),
    provider_stop_reason: report.providerCall?.stopReason ?? null,
    ...usageColumns("provider", callUsage),
    provider_total_tokens: callUsage?.totalTokens ?? null,
    selector_latency_ms: report.selectorLatencyMs,
    provider_latency_ms: report.providerLatencyMs,
    total_latency_ms: report.totalLatencyMs,
    received_at: report.receivedAt,
    completed_at: report.completedAt,
    benchmark_replay_cost_usd: report.benchmarkReplayCostUsd,
    benchmark_replay_raw_cost_usd: report.benchmarkReplayRawCostUsd,
    benchmark_model_id: report.benchmarkModelId,
    benchmark_estimator_version: report.benchmarkEstimatorVersion,
    benchmark_input_rate_usd_per_mtok: report.benchmarkInputRateUsdPerMtok,
    benchmark_cached_input_rate_usd_per_mtok: report.benchmarkCachedInputRateUsdPerMtok,
    benchmark_cache_write_rate_usd_per_mtok: report.benchmarkCacheWriteRateUsdPerMtok,
    benchmark_output_rate_usd_per_mtok: report.benchmarkOutputRateUsdPerMtok,
    metadata_json: JSON.stringify({
      organization_id: report.organizationId,
      router_id: report.routerId,
      cost_source: "pi_registry",
    }),
  };
}

/**
 * `router_fee_event`: Dari's fee for a request whose model the selector chose
 * and that a managed or own provider key served. Personal subscriptions,
 * failed requests, single-candidate bypasses, and turns without a decision
 * owe nothing.
 */
function routerFeeRow(report: RoutingRequestReport): Record<string, unknown> | null {
  if (report.selector === null) return null;
  const details = report.decisionDetails ?? {};
  if (details.selector_policy_bypass === "single_candidate") return null;
  const attempts = report.billingProviderAttempts;
  const outcome = report.billingTerminalOutcome;
  if (!attempts?.length || (outcome !== "completed" && outcome !== "customer_canceled")) return null;
  const terminal = attempts[attempts.length - 1]!;
  if (terminal.outcome !== outcome || (terminal.provider_key_source !== "managed" && terminal.provider_key_source !== "user")) {
    return null;
  }
  return {
    id: newId("cost"),
    organization_id: report.organizationId,
    event_kind: "router_fee",
    provider: "dari",
    managed: true,
    provider_request_id: report.requestId,
    model: report.selectedModel,
    total_cost_usd: ROUTER_DECISION_FEE_USD,
    started_at: report.receivedAt,
    ended_at: report.completedAt,
    metadata_json: JSON.stringify({
      source: "routing_api",
      router_id: report.routerId,
      request_id: report.requestId,
      provider_key_source: report.providerKeySource,
      selector_model: report.selector.selectorModel,
      decision_source: details.decision_source ?? null,
    }),
  };
}

/**
 * `_apply_prefix_state`: upsert the turn's prefix entry and refresh the
 * touched one. Freshness is stamped with `received_at` (provider caches are
 * read at the start of the serving request) and only ever advances, so the
 * fast prefix-state write and this full report apply in either order.
 */
async function applyPrefixState(
  sql: SQL,
  args: {
    routerId: string;
    receivedAt: string;
    prefixEntry: PrefixEntryReport | null;
    touchedPrefixHash: string | null;
    cleanupProbability: number;
  },
): Promise<void> {
  const cacheClock = args.receivedAt;
  const entry = args.prefixEntry;
  if (entry !== null) {
    // One atomic upsert: a SELECT-then-merge would let the loser of an
    // INSERT race abort the whole transaction (and with it the request
    // row). Pending-lease state is owned by the pending-lease write, so a
    // re-application keeps it, and never lowers a fence a deeper clear or
    // stamp already raised.
    const values = {
      prefix_hash: entry.prefixHash,
      loose_prefix_hash: entry.loosePrefixHash,
      router_id: args.routerId,
      conversation_id: clipOptionalString(entry.conversationId, CONVERSATION_ID_MAX_CHARS),
      model: clipOptionalString(entry.model, MODEL_NAME_MAX_CHARS),
      provider: clipOptionalString(entry.provider, MODEL_NAME_MAX_CHARS),
      next_model: clipOptionalString(entry.nextModel, MODEL_NAME_MAX_CHARS),
      next_reasoning_effort: entry.nextReasoningEffort,
      message_depth: entry.messageDepth,
      provider_block_depth: entry.providerBlockDepth,
      prompt_anchor_depth: entry.promptAnchorDepth,
      input_tokens: entry.inputTokens,
      cache_read_tokens: entry.cacheReadTokens,
      cache_write_tokens: entry.cacheWriteTokens,
      prompt_tokens: entry.promptTokens,
      benchmark_replay_depth: entry.benchmarkReplayDepth,
      tool_choice_fp: entry.toolChoiceFp,
      response_format_fp: entry.responseFormatFp,
      reasoning_bucket: clipOptionalString(entry.reasoningBucket, REASONING_BUCKET_MAX_CHARS),
      lease_turns_remaining: entry.leaseTurnsRemaining,
      pending_lease_model: entry.pendingLeaseModel,
      pending_lease_reasoning_effort: entry.pendingLeaseReasoningEffort,
      pending_lease_turns: entry.pendingLeaseTurns,
      pending_lease_reason: entry.pendingLeaseReason,
      pending_lease_output_text: clipOptionalString(entry.pendingLeaseOutputText, PENDING_LEASE_OUTPUT_TEXT_MAX_CHARS),
      // Every row carries a fence at its own conversation depth so a slow
      // prefetch decided earlier cannot stamp rows appended after a newer
      // clear or stamp.
      pending_lease_decided_at_depth: entry.leaseDepth,
      reason: clipOptionalString(entry.reason, REASON_MAX_CHARS),
      updated_at: cacheClock,
    };
    await sql`
      INSERT INTO routing_prefix_entries ${sql(values)}
      ON CONFLICT (prefix_hash) DO UPDATE SET
        loose_prefix_hash = excluded.loose_prefix_hash,
        router_id = excluded.router_id,
        conversation_id = excluded.conversation_id,
        model = excluded.model,
        provider = excluded.provider,
        next_model = excluded.next_model,
        next_reasoning_effort = excluded.next_reasoning_effort,
        message_depth = excluded.message_depth,
        provider_block_depth = excluded.provider_block_depth,
        prompt_anchor_depth = excluded.prompt_anchor_depth,
        input_tokens = excluded.input_tokens,
        cache_read_tokens = excluded.cache_read_tokens,
        cache_write_tokens = excluded.cache_write_tokens,
        prompt_tokens = excluded.prompt_tokens,
        benchmark_replay_depth = excluded.benchmark_replay_depth,
        tool_choice_fp = excluded.tool_choice_fp,
        response_format_fp = excluded.response_format_fp,
        reasoning_bucket = excluded.reasoning_bucket,
        lease_turns_remaining = excluded.lease_turns_remaining,
        reason = excluded.reason,
        updated_at = excluded.updated_at,
        pending_lease_decided_at_depth = greatest(
          coalesce(routing_prefix_entries.pending_lease_decided_at_depth, 0),
          excluded.pending_lease_decided_at_depth
        )
      WHERE routing_prefix_entries.updated_at < excluded.updated_at
    `;
  }
  if (args.touchedPrefixHash !== null) {
    // Out-of-order ingest must not move a fresher entry's clock backward.
    await sql`
      UPDATE routing_prefix_entries SET updated_at = ${cacheClock}::timestamptz
      WHERE prefix_hash = ${args.touchedPrefixHash} AND updated_at < ${cacheClock}::timestamptz
    `;
  }
  if (Math.random() < args.cleanupProbability) {
    const now = Date.now();
    await sql`DELETE FROM routing_prefix_entries WHERE updated_at < ${new Date(now - ROUTING_PREFIX_RETENTION_MS).toISOString()}::timestamptz`;
    await sql`DELETE FROM routing_session_pins WHERE updated_at < ${new Date(now - SESSION_PIN_RETENTION_MS).toISOString()}::timestamptz`;
  }
}
