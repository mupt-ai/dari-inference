import { bearerToken } from "@mupt-ai/dari-gateway/http/auth";
import { errorResponse, HttpError } from "@mupt-ai/dari-gateway/http/errors";
import { parseJsonRequest } from "@mupt-ai/dari-gateway/ingress/json";
import { isRecord } from "@mupt-ai/dari-router/policy-engine";
import type { InteractionRequest } from "@mupt-ai/dari-gateway/interaction/types";
import { DEFAULT_ROUTER_ALIAS } from "@mupt-ai/dari-gateway/platform/routing_contract";

import { authenticateApiKey, type AuthenticatedApiKey } from "../auth/api_keys";
import { credentialCipher, type CredentialCipher } from "../credentials/cipher";
import { sharedRoutingDb, type RoutingDb } from "../db/client";
import { captureSyncedRouterOutcome } from "../observability/posthog";
import { routingIngestFromDb, type RoutingIngest } from "../platform/hosted_ingest";
import { boundedIngestBody } from "../platform/hosted_platform";
import { defaultRouter, liveRouter, modelSettings, type RouterRow } from "../store/resolve_reads";
import { liveUserAccounts } from "../store/subscriptions";
import { ReportError } from "../store/routing_report";
import { conversationTitleTaskForRequest, trackConversationTitle, type ConversationTitleTask } from "../telemetry/conversations/title";

/**
 * A connected local gateway's sync with hosted Dari, under an organization
 * API key that acts for a user: the requests it served, for Activity, and the
 * accounts on Dari, so it can drop a plan that moved there. A computer's
 * plans themselves stay on it.
 */

const MAX_SUBSCRIPTIONS = 64;
const MAX_REQUESTS = 16;
const MAX_TEXT = 512;

const JSON_HEADERS = { "Content-Type": "application/json", "Cache-Control": "no-store" };

function invalid(message: string): never {
  throw new HttpError(400, message, "invalid_request_error");
}

function text(value: unknown, field: string): string {
  if (typeof value !== "string" || !value.trim() || value.length > MAX_TEXT) invalid(`${field} must be a non-empty string.`);
  return value;
}

function optionalText(value: unknown, field: string): string | null {
  return value === undefined || value === null ? null : text(value, field);
}

function time(value: unknown, field: string): string {
  // An offset is required so every stored time reads back as an aware UTC time.
  if (typeof value !== "string" || !/(Z|[+-]\d{2}:?\d{2})$/i.test(value) || Number.isNaN(Date.parse(value))) {
    invalid(`${field} must be an ISO 8601 time with an offset.`);
  }
  return new Date(value).toISOString();
}

async function authenticate(request: Request, db: () => RoutingDb): Promise<AuthenticatedApiKey & { credentialUserId: string }> {
  const apiKey = bearerToken(request.headers);
  const auth = await db().run((sql) => authenticateApiKey(sql, apiKey, { requiredKeyType: null }));
  if (auth === null) throw new HttpError(401, "Missing or invalid API key.", "authentication_error");
  if (auth.credentialUserId === null) {
    throw new HttpError(403, "This API key acts for no user; create one for yourself to sync a gateway.", "permission_error");
  }
  return { ...auth, credentialUserId: auth.credentialUserId };
}

/**
 * `PUT /v1/gateway/subscriptions`, which gateways before this release still
 * call with their plans. Nothing is stored: a computer's plans stay on it.
 * `on_dari` names the reported plans whose account the user connected on Dari
 * after connecting it there: Dari's plan serves that computer too, so the
 * gateway drops its copy. Newer gateways work that out from
 * `GET /v1/gateway/accounts`. Only the account id matches, never the email
 * alone: one email can hold several ChatGPT workspaces or Claude
 * organizations.
 */
export async function handleGatewaySubscriptions(
  request: Request,
  db: () => RoutingDb = sharedRoutingDb,
  cipher: () => CredentialCipher = sharedCipher,
): Promise<Response> {
  try {
    const auth = await authenticate(request, db);
    const body = await parseJsonRequest(request);
    if (!Array.isArray(body.subscriptions) || body.subscriptions.length > MAX_SUBSCRIPTIONS) {
      invalid(`subscriptions must be a list of at most ${MAX_SUBSCRIPTIONS}.`);
    }
    const reported = body.subscriptions.map((value: unknown, index: number) => {
      const field = `subscriptions[${index}]`;
      if (!isRecord(value)) invalid(`${field} must be an object.`);
      return {
        localId: text(value.local_id, `${field}.local_id`),
        provider: text(value.provider, `${field}.provider`),
        accountId: optionalText(value.account_id, `${field}.account_id`),
        connectedAt: time(value.connected_at, `${field}.connected_at`),
      };
    });
    const onDari = reported.length === 0 ? [] : await db().run((sql) => liveUserAccounts(sql, auth.credentialUserId, cipher()));
    const moved = reported.filter((plan) => plan.accountId !== null && onDari.some((account) =>
      account.provider === plan.provider
      && account.accountId === plan.accountId
      && account.connectedAt > new Date(plan.connectedAt)));
    return new Response(
      JSON.stringify({ subscriptions: [], on_dari: moved.map((plan) => plan.localId) }),
      { headers: JSON_HEADERS },
    );
  } catch (error) {
    return errorResponse(error);
  }
}

let accountsCipher: CredentialCipher | undefined;
const sharedCipher = (): CredentialCipher => (accountsCipher ??= credentialCipher());

/**
 * `GET /v1/gateway/accounts`: the accounts the user's plans hold on hosted
 * Dari, for a gateway about to connect a sign-in, and for one dropping a plan
 * whose account was since connected here. Identities, names, and when each
 * was connected, never a token.
 */
export async function handleGatewayAccounts(
  request: Request,
  db: () => RoutingDb = sharedRoutingDb,
  cipher: () => CredentialCipher = sharedCipher,
): Promise<Response> {
  try {
    const auth = await authenticate(request, db);
    const hosted = await db().run((sql) => liveUserAccounts(sql, auth.credentialUserId, cipher()));
    const accounts = hosted.map((account) => ({
      provider: account.provider,
      account_id: account.accountId,
      account_email: account.accountEmail,
      where: "dari",
      name: account.name,
      gateway_name: null,
      connected_at: account.connectedAt.toISOString(),
    }));
    return new Response(JSON.stringify({ accounts }), { headers: JSON_HEADERS });
  } catch (error) {
    return errorResponse(error);
  }
}

/**
 * `GET /v1/gateway/routers/<id>` and `GET /v1/gateway/router` (the
 * organization's default): what a connected gateway needs to serve the
 * router: every enabled model in row order with its thinking levels and
 * sources (whatever Dari can serve now), and the router's settings a gateway
 * applies. A key reads only its own organization's routers.
 */
export async function handleGatewayRouter(
  request: Request,
  routerId: string | null,
  db: () => RoutingDb = sharedRoutingDb,
): Promise<Response> {
  try {
    const auth = await authenticate(request, db);
    const body = await db().run(async (sql) => {
      let router: RouterRow | null;
      if (routerId === null) {
        router = await defaultRouter(sql, auth.organizationId);
      } else {
        router = await liveRouter(sql, routerId);
      }
      if (router === null || router.organization_id !== auth.organizationId) return null;
      const levels = (router.model_thinking_levels ?? {}) as Record<string, string[]>;
      const models = (await modelSettings(sql, router.id)).map((row) => ({
        id: row.model_id,
        thinking: levels[row.model_id] ?? null,
        sources: row.sources,
      }));
      return {
        models,
        reset_min_hours: router.reset_min_hours,
        native_compaction: router.native_compaction,
        zdr: router.zdr,
        session_pinning: router.session_pinning,
        retries: router.primary_retries,
        role_models: router.role_models ?? {},
        role_prompts: router.role_prompts ?? {},
        // Custom routing rules run only on hosted Dari.
        custom_rules: router.routing_strategy === "custom",
      };
    });
    if (body === null) throw new HttpError(404, "Router not found.", "not_found_error");
    return new Response(JSON.stringify(body), { headers: JSON_HEADERS });
  } catch (error) {
    return errorResponse(error);
  }
}

async function ownsRequest(db: RoutingDb, recordId: string, organizationId: string): Promise<boolean> {
  const [row] = (await db.run(
    (sql) => sql`SELECT organization_id FROM routing_requests WHERE id = ${recordId}`,
  )) as Array<{ organization_id: string }>;
  return row?.organization_id === organizationId;
}

/**
 * `POST /v1/gateway/requests`: stores requests a local gateway served in the
 * hosted request log, as the key's organization, key, and user. A request ID
 * already stored is kept, so a retried sync never duplicates one. An entry
 * with `hosted_request_id` is a request the gateway handed hosted Dari: its
 * routing decision joins hosted's row, and waits in `pending` until that row
 * is stored.
 */
export async function handleGatewayRequests(
  request: Request,
  db: () => RoutingDb = sharedRoutingDb,
  ingest: RoutingIngest = routingIngestFromDb(db),
): Promise<Response> {
  try {
    const auth = await authenticate(request, db);
    const body = await parseJsonRequest(request);
    text(body.gateway_id, "gateway_id");
    if (!Array.isArray(body.requests) || body.requests.length < 1 || body.requests.length > MAX_REQUESTS) {
      invalid(`requests must contain between 1 and ${MAX_REQUESTS} entries.`);
    }
    const stored: string[] = [];
    const pending: string[] = [];
    const rejected: Array<{ request_id: string | null; error: string }> = [];
    // A gateway serves the user's default router as `default`, as hosted
    // routing does; the log names the router itself.
    let defaultRouterId: Promise<string | null> | undefined;
    const routerId = (id: unknown) => {
      if (id !== DEFAULT_ROUTER_ALIAS) return id;
      defaultRouterId ??= db().run(async (sql) => (await defaultRouter(sql, auth.organizationId))?.id ?? null);
      return defaultRouterId.then((found) => found ?? id);
    };
    for (const [index, entry] of body.requests.entries()) {
      if (!isRecord(entry) || !isRecord(entry.row)) invalid(`requests[${index}].row must be an object.`);
      const title = optionalText(entry.title, `requests[${index}].title`);
      const hostedRequestId = optionalText(entry.hosted_request_id, `requests[${index}].hosted_request_id`);
      const requestId = typeof entry.row.request_id === "string" ? entry.row.request_id : null;
      const row = {
        ...entry.row,
        router_id: await routerId(entry.row.router_id),
        organization_id: auth.organizationId,
        api_key_id: auth.apiKeyId,
        attributed_user_id: auth.credentialUserId,
      };
      try {
        // A request hosted served is hosted's row; this gateway adds its decision.
        if (hostedRequestId !== null) {
          const outcome = await ingest.recordGatewayDecision({
            organizationId: auth.organizationId,
            hostedRequestId,
            payload: JSON.parse(boundedIngestBody(row)),
          });
          if (outcome === "stored") stored.push(hostedRequestId);
          else if (outcome === "pending") pending.push(hostedRequestId);
          else rejected.push({ request_id: hostedRequestId, error: "No request hosted Dari served has this ID." });
          continue;
        }
        const { id: recordId, created } = await ingest.recordRequest(JSON.parse(boundedIngestBody(row)));
        // A request ID already stored by another organization is not this caller's row.
        if (!(await ownsRequest(db(), recordId, auth.organizationId))) {
          rejected.push({ request_id: requestId, error: "request_id is already in use." });
          continue;
        }
        // A retried sync resends rows already stored; analytics count each once.
        if (created) captureSyncedRouterOutcome(auth.credentialUserId, row);
        if (title !== null) await ingest.recordTitle(recordId, title);
        else titleInBackground(ingest, recordId, row);
        stored.push(requestId ?? recordId);
      } catch (error) {
        if (!(error instanceof ReportError)) throw error;
        rejected.push({ request_id: requestId, error: error.message });
      }
    }
    return new Response(JSON.stringify({ stored, pending, rejected }), { headers: JSON_HEADERS });
  } catch (error) {
    return errorResponse(error);
  }
}

/**
 * A gateway names no conversations of its own, so hosted does it from the
 * request the row retains (none is retained under ZDR or for a private one).
 */
function titleInBackground(ingest: RoutingIngest, recordId: string, row: Record<string, unknown>): void {
  const task = syncedTitleTask(row);
  if (task !== null) {
    trackConversationTitle(recordId, task, { eligible: ingest.eligibleTitle, report: ingest.recordTitle });
  }
}

/**
 * The title task for a synced row. Whether its conversation still wants a
 * title is for the store to say, so any request may start one. A Codex
 * request is told apart by its client turn IDs, the last of which is its
 * current turn, as its headers would have said.
 */
export function syncedTitleTask(row: Record<string, unknown>): ConversationTitleTask | null {
  if (typeof row.client_request_json !== "string") return null;
  let parsed: unknown;
  try {
    parsed = JSON.parse(row.client_request_json);
  } catch {
    return null;
  }
  if (!isRecord(parsed)) return null;
  const interaction = parsed as unknown as InteractionRequest;
  let userTurnId: string | undefined;
  for (const item of Array.isArray(interaction.items) ? interaction.items : []) {
    if (item.type === "message" && item.role === "user" && item.clientTurnId) userTurnId = item.clientTurnId;
  }
  return conversationTitleTaskForRequest({
    interaction,
    isNewConversation: true,
    zdr: row.zdr === true,
    ...(userTurnId === undefined ? {} : { harnessConversationIdentity: { kind: "codex_thread", value: "synced", userTurnId } }),
  });
}
