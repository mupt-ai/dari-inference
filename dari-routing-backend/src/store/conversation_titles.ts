import type { SQL } from "bun";

import type { RoutingDb } from "../db/client";
import { asciiJson, clipOptionalDisplayString } from "./text";

const CONVERSATION_TITLE_MAX_CHARS = 80;
const TITLE_REFRESH_USER_TURN = 10;

export type ConversationTitleGeneration = "initial" | "refresh";
export type ConversationTitleTrigger = "initial_candidate" | "user_turn";

type TitleRequest = {
  id: string;
  zdr: boolean;
  organization_id: string | null;
  router_id: string | null;
  api_key_id: string | null;
  attributed_user_id: string | null;
  source_protocol: string | null;
  conversation_id: string | null;
  agent_session_id: string | null;
  request_kind: string | null;
  conversation_title: string | null;
};

type ScopedTitleRequest = TitleRequest & { organization_id: string; router_id: string; source_protocol: string; conversation_id: string };

/**
 * Port of `RoutingConversationTitleService.eligible_generation`: which title
 * the conversation of a stored request (by row ID) still wants, from its
 * persisted, protocol-scoped history.
 */
export async function eligibleConversationTitleGeneration(
  db: RoutingDb,
  requestRecordId: string,
  trigger: ConversationTitleTrigger,
): Promise<ConversationTitleGeneration | null> {
  return await db.run(async (sql) => {
    const request = await titleRequest(sql, requestRecordId, false);
    if (!hasCompleteTitleScope(request)) return null;
    if (!routerAllowsTitles(await titleRouter(sql, request.router_id), request)) return null;
    return titleGeneration(await conversationHistory(sql, request), request, trigger);
  });
}

/**
 * Port of `RoutingConversationTitleService.record_title`: stores the title
 * when the request's conversation still wants one. Concurrent titles for one
 * conversation serialize on a transaction-scoped advisory lock keyed exactly
 * as the control plane keys it, so both services exclude each other.
 */
export async function recordConversationTitle(db: RoutingDb, requestRecordId: string, title: string): Promise<boolean> {
  const normalized = clipOptionalDisplayString(title, CONVERSATION_TITLE_MAX_CHARS);
  if (normalized === null) return false;
  return await db.run((sql) =>
    sql.begin(async (tx) => {
      const unlocked = await titleRequest(tx, requestRecordId, false);
      if (!hasCompleteTitleScope(unlocked)) return false;
      await tx`SELECT pg_advisory_xact_lock(hashtextextended(${scopeLockKey(unlocked)}, 0))`;
      const request = await titleRequest(tx, requestRecordId, true);
      if (
        !hasCompleteTitleScope(request)
        || !routerAllowsTitles(await titleRouter(tx, request.router_id), request)
        || request.conversation_title !== null
      ) {
        return false;
      }
      const trigger: ConversationTitleTrigger = request.request_kind === "user_message" ? "user_turn" : "initial_candidate";
      if (titleGeneration(await conversationHistory(tx, request), request, trigger) === null) return false;
      await tx`UPDATE routing_requests SET conversation_title = ${normalized} WHERE id = ${request.id}`;
      return true;
    }),
  );
}

async function titleRequest(sql: SQL, id: string, forUpdate: boolean): Promise<TitleRequest | undefined> {
  const [row] = (await (forUpdate
    ? sql`
      SELECT id, zdr, organization_id, router_id, api_key_id, attributed_user_id, source_protocol,
        conversation_id, agent_session_id, request_kind, conversation_title
      FROM routing_requests WHERE id = ${id} FOR UPDATE`
    : sql`
      SELECT id, zdr, organization_id, router_id, api_key_id, attributed_user_id, source_protocol,
        conversation_id, agent_session_id, request_kind, conversation_title
      FROM routing_requests WHERE id = ${id}`)) as TitleRequest[];
  return row;
}

function hasCompleteTitleScope(request: TitleRequest | undefined): request is ScopedTitleRequest {
  return (
    request !== undefined
    && !request.zdr
    && request.organization_id !== null
    && request.router_id !== null
    && request.source_protocol !== null
    && request.conversation_id !== null
  );
}

/**
 * A request's session: its agent session when it has one, else its
 * conversation, else the request itself. The same expression as the
 * `ix_routing_requests_conversation_key` index, so history is an index range.
 */
function sessionMarker(request: ScopedTitleRequest): string {
  return request.agent_session_id || request.conversation_id || request.id;
}

function scopeLockKey(request: ScopedTitleRequest): string {
  return asciiJson([
    request.organization_id,
    request.router_id,
    request.api_key_id,
    request.attributed_user_id,
    request.source_protocol,
    sessionMarker(request),
  ]);
}

type TitleRouter = { organization_id: string; zdr: boolean };
type HistoryRow = { id: string; request_kind: string | null; conversation_title: string | null };

async function titleRouter(sql: SQL, routerId: string): Promise<TitleRouter | undefined> {
  const [router] = (await sql`
    SELECT organization_id, zdr FROM model_routers WHERE id = ${routerId}
  `) as TitleRouter[];
  return router;
}

/** The request's protocol-scoped conversation, oldest first. */
async function conversationHistory(sql: SQL, request: ScopedTitleRequest): Promise<HistoryRow[]> {
  return (await sql`
    SELECT id, request_kind, conversation_title FROM routing_requests
    WHERE organization_id = ${request.organization_id}
      AND router_id = ${request.router_id}
      AND api_key_id IS NOT DISTINCT FROM ${request.api_key_id}
      AND attributed_user_id IS NOT DISTINCT FROM ${request.attributed_user_id}
      AND source_protocol = ${request.source_protocol}
      AND coalesce(nullif(agent_session_id, ''), nullif(conversation_id, ''), id) = ${sessionMarker(request)}
    ORDER BY received_at, id
  `) as HistoryRow[];
}

function routerAllowsTitles(router: TitleRouter | undefined, request: ScopedTitleRequest): boolean {
  return router !== undefined && router.organization_id === request.organization_id && !router.zdr;
}

/** Which title the conversation still wants, from its ordered history. */
function titleGeneration(
  history: HistoryRow[],
  request: ScopedTitleRequest,
  trigger: ConversationTitleTrigger,
): ConversationTitleGeneration | null {
  let userTurn = 0;
  let requestUserTurn = 0;
  let hasTitle = false;
  let hasTitleAtOrAfterRefreshTurn = false;
  for (const row of history) {
    if (row.request_kind === "user_message") userTurn += 1;
    if (row.id === request.id) requestUserTurn = userTurn;
    if (row.conversation_title !== null) {
      hasTitle = true;
      if (userTurn >= TITLE_REFRESH_USER_TURN) hasTitleAtOrAfterRefreshTurn = true;
    }
  }
  if (!hasTitle) return "initial";
  if (
    trigger === "user_turn"
    && request.request_kind === "user_message"
    && requestUserTurn >= TITLE_REFRESH_USER_TURN
    && !hasTitleAtOrAfterRefreshTurn
  ) {
    return "refresh";
  }
  return null;
}
