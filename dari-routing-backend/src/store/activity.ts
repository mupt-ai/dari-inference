import type { SQL } from "bun";
import type { ActivityCaller, SessionGitEvents } from "@mupt-ai/dari-gateway/activity/http";
import { pyRepr } from "@mupt-ai/dari-gateway/activity/conversation_records";
import { activityError } from "@mupt-ai/dari-gateway/activity/params";

import { authenticateApiKey } from "../auth/api_keys";
import { InvalidSupabaseToken, type SupabaseJwtVerifier } from "../auth/supabase_jwt";
import type { RoutingDb } from "../db/client";
import { newId } from "../db/ids";

// The control plane's platform admins (`application/admin.py`), who may
// manage any organization.
const PLATFORM_ADMIN_EMAILS = new Set(["avyay@mupt.ai", "ben@mupt.ai"]);

/**
 * The Activity caller check: the route auth of `/organizations/{id}` (a user
 * session JWT for an ID, an org management API key for `current`), then
 * membership. An owner or admin reads the organization; a member reads only
 * the sessions attributed to them (`ownOnly`). 401 for a caller it cannot
 * authenticate, 403 or 404 for one outside the organization, each with the
 * API's own detail. A session is verified before a connection is taken, so a
 * JWKS fetch never holds one inference needs.
 */
export async function activityCaller(
  db: RoutingDb,
  verifyJwt: () => SupabaseJwtVerifier,
  organizationRef: string,
  token: string,
): Promise<Required<ActivityCaller>> {
  const current = organizationRef === "current";
  const unauthenticated = () =>
    activityError(401, current ? "Missing or invalid API key" : "Missing or invalid user session");
  if (!token) throw unauthenticated();

  let subject: string | undefined;
  if (!current) {
    if (token.split(".").length !== 3) throw unauthenticated();
    try {
      subject = await verifyJwt()(token);
    } catch (error) {
      if (error instanceof InvalidSupabaseToken) throw unauthenticated();
      throw error;
    }
  }
  return await db.run((sql) => callerMembership(sql, organizationRef, token, subject, unauthenticated));
}

async function callerMembership(
  sql: SQL,
  organizationRef: string,
  token: string,
  subject: string | undefined,
  unauthenticated: () => Error,
): Promise<Required<ActivityCaller>> {
  let organizationId: string;
  let userId: string;
  if (subject === undefined) {
    const key = await authenticateApiKey(sql, token);
    if (key === null) throw unauthenticated();
    organizationId = key.organizationId;
    userId = key.userId;
  } else {
    const user = await userIdForSubject(sql, subject);
    if (user === null) throw activityError(403, "User has not been bootstrapped yet. Call POST /v1/me/bootstrap first.");
    organizationId = organizationRef;
    userId = user;
  }
  const access = await organizationAccess(sql, organizationId, userId);
  return { organizationId, userId, ownOnly: !managesOrganization(access, organizationId, userId) };
}

/** The organization's state for one user: live, their role if any, and their email. */
export type OrganizationAccess = {
  live: boolean;
  role: string | null;
  email: string | null;
} | null;

/**
 * Whether a user in an organization manages it, given what the store loaded:
 * true for an owner or admin, false for a member. Throws for a user outside
 * it. A platform admin who is not a member manages it as an admin.
 */
export function managesOrganization(access: OrganizationAccess, organizationId: string, userId: string): boolean {
  if (!access?.live) throw activityError(404, `Unknown organization ${pyRepr(organizationId)}.`);
  const role = access.role ?? (PLATFORM_ADMIN_EMAILS.has(access.email ?? "") ? "ADMIN" : null);
  if (role === null) {
    throw activityError(403, `User ${pyRepr(userId)} cannot access organization ${pyRepr(organizationId)}.`);
  }
  if (role === "OWNER" || role === "ADMIN") return true;
  if (role === "MEMBER") return false;
  throw activityError(403, `User ${pyRepr(userId)} cannot manage organization ${pyRepr(organizationId)}.`);
}

async function userIdForSubject(sql: SQL, subject: string): Promise<string | null> {
  const [user] = (await sql`SELECT id FROM users WHERE supabase_user_id = ${subject}`) as Array<{ id: string }>;
  return user?.id ?? null;
}

async function organizationAccess(sql: SQL, organizationId: string, userId: string): Promise<OrganizationAccess> {
  const [row] = (await sql`
    SELECT
      o.deleted_at IS NULL AS live,
      m.role,
      (SELECT lower(trim(email)) FROM users WHERE id = ${userId}) AS email
    FROM organizations o
    LEFT JOIN organization_memberships m ON m.organization_id = o.id AND m.user_id = ${userId}
    WHERE o.id = ${organizationId}
  `) as Array<{ live: boolean; role: string | null; email: string | null }>;
  return row ?? null;
}

/**
 * Store the commits a session's git hook reported, now. A commit the
 * session already has is kept once, so a hook can run again.
 */
export async function saveSessionGitEvents(sql: SQL, write: SessionGitEvents): Promise<void> {
  await sql.begin(async (tx) => {
    const known = new Set(await committedShasForSession(tx, write.organizationId, write.agentSessionId));
    for (const event of write.events) {
      if (known.has(event.commit_sha)) continue;
      await insertGitEvent(tx, write, event);
    }
  });
}

async function committedShasForSession(
  sql: SQL,
  organizationId: string,
  agentSessionId: string,
): Promise<Array<string | null>> {
  const rows = (await sql`
    SELECT commit_sha FROM routing_git_events
    WHERE organization_id = ${organizationId}
      AND agent_session_id = ${agentSessionId}
      AND kind = 'commit'
  `) as Array<{ commit_sha: string | null }>;
  return rows.map((row) => row.commit_sha);
}

async function insertGitEvent(
  sql: SQL,
  write: SessionGitEvents,
  event: SessionGitEvents["events"][number],
): Promise<void> {
  await sql`
    INSERT INTO routing_git_events
      (id, organization_id, routing_request_id, source_protocol, agent_session_id, occurred_at,
       ordinal, kind, repository, number, title, branch, commit_sha)
    VALUES
      (${newId("rge")}, ${write.organizationId}, NULL, ${write.sourceProtocol}, ${write.agentSessionId}, now(),
       ${event.ordinal}, ${event.kind}, ${event.repository}, ${event.number}, ${event.title}, ${event.branch},
       ${event.commit_sha})
  `;
}
