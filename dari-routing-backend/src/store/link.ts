import type { SQL } from "bun";
import { HttpError } from "@mupt-ai/dari-gateway/http/errors";
import { budgetBody, limitsBody, validLimits } from "@mupt-ai/dari-gateway/link/budget";
import type { LinkPin, LinkTokenIssue, LinkTokenKind } from "@mupt-ai/dari-gateway/link/grants";
import { LINK_PERSONAL_CLIENT_ID, type LinkGrantRecord, type LinkStore } from "@mupt-ai/dari-gateway/link/service";
import type { LinkBudget, LinkLimit } from "@mupt-ai/dari-gateway/platform/platform";

import type { RoutingDb } from "../db/client";
import { newId } from "../db/ids";

/**
 * Dari Link's storage on hosted Dari: the Link tables in the control plane's
 * Postgres, ported from `agent_host.application.link`. Each method is one
 * atomic step and decides nothing; the rules are the gateway's
 * (link/service.ts). Times cross as epoch milliseconds.
 */
type Args<K extends keyof LinkStore> = Parameters<LinkStore[K]>;

export function linkStore(db: () => RoutingDb): LinkStore {
  const run = <T>(use: (sql: SQL) => Promise<T>) => db().run(use);
  return {
    appRecord: (...args) => run((sql) => appRecord(sql, ...args)),
    redeemCode: (...args) => run((sql) => redeemCode(sql, ...args)),
    tokenRecord: (...args) => run((sql) => tokenRecord(sql, ...args)),
    issueTokens: (...args) => run((sql) => issueTokens(sql, ...args)),
    deleteToken: (...args) => run((sql) => deleteToken(sql, ...args)),
    revokeGrant: (...args) => run((sql) => revokeGrant(sql, ...args)),
    usageRecords: (...args) => run((sql) => usageRecords(sql, ...args)),
    grants: (...args) => run((sql) => grants(sql, ...args)),
    grant: (...args) => run((sql) => grant(sql, ...args)),
    saveGrant: (...args) => run((sql) => saveGrant(sql, ...args)),
    createEndpoint: (...args) => run((sql) => createEndpoint(sql, ...args)),
    updateGrant: (...args) => run((sql) => updateGrant(sql, ...args)),
    budgetUses: (...args) => run((sql) => budgetUses(sql, ...args)),
  };
}

async function appRecord(sql: SQL, ...[clientId]: Args<"appRecord">) {
  const [app] = await sql`
    SELECT id, name, redirect_uris, client_secret_hash
    FROM link_apps WHERE id = ${clientId} AND disabled_at IS NULL
  `;
  if (!app) return null;
  return {
    clientId: app.id,
    name: app.name,
    redirectUris: [...app.redirect_uris],
    confidential: app.client_secret_hash !== null,
    clientSecretHash: app.client_secret_hash,
  };
}

// The code is spent in the same transaction that stores its first tokens.
async function redeemCode(sql: SQL, ...[{ codeHash, clientId, redirectUri, codeChallenge, tokens, now }]: Args<"redeemCode">) {
  return sql.begin(async (tx) => {
    const [grant] = await tx`
      UPDATE link_grants
      SET code_hash = NULL, code_challenge = NULL, code_expires_at = NULL
      WHERE code_hash = ${codeHash}
        AND app_id = ${clientId}
        AND redirect_uri = ${redirectUri}
        AND code_challenge = ${codeChallenge}
        AND code_expires_at > ${at(now)}::timestamptz
        AND revoked_at IS NULL
      RETURNING id
    `;
    if (!grant) return null;
    await insertTokens(tx, grant.id, tokens);
    return grant.id as string;
  });
}

async function tokenRecord(sql: SQL, ...[tokenHash]: Args<"tokenRecord">) {
  const [row] = await sql`
    SELECT
      t.kind, t.pins, t.tags,
      ${sql.unsafe(micros("t.expires_at"))} AS expires_at,
      ${sql.unsafe(micros("t.rotated_at"))} AS rotated_at,
      g.id AS grant_id, g.app_id, g.credential_ids, g.budget, g.credential_limits,
      ${sql.unsafe(micros("g.revoked_at"))} AS revoked_at, g.revoked_by,
      ${sql.unsafe(USABLE)} AS usable
    FROM link_tokens t
    JOIN link_grants g ON g.id = t.grant_id
    WHERE t.token_hash = ${tokenHash}
  `;
  if (!row) return null;
  const kind = row.kind as LinkTokenKind;
  return {
    kind,
    expiresAt: milliseconds(row.expires_at),
    rotatedAt: milliseconds(row.rotated_at),
    pins: kind === "child" ? pinsFrom(row.pins) : null,
    tags: row.tags,
    grantId: row.grant_id,
    clientId: row.app_id,
    credentialIds: [...row.credential_ids],
    budget: budgetFrom(row.budget),
    limits: limitsFrom(row.credential_limits),
    revokedAt: milliseconds(row.revoked_at),
    revokedBy: row.revoked_by,
    usable: row.usable === true,
  };
}

async function issueTokens(sql: SQL, ...[{ grantId, tokens, rotate, now, forgetBefore }]: Args<"issueTokens">) {
  return sql.begin(async (tx) => {
    // The grant's row lock orders this against a revoke.
    const [grant] = await tx`SELECT revoked_at FROM link_grants WHERE id = ${grantId} FOR UPDATE`;
    if (!grantIsLive(grant)) return "revoked" as const;
    if (rotate !== undefined) {
      const rotated = await tx`
        UPDATE link_tokens SET rotated_at = ${at(now)}::timestamptz
        WHERE token_hash = ${rotate} AND grant_id = ${grantId} AND rotated_at IS NULL
        RETURNING token_hash
      `;
      // Rolled back with nothing stored: another request rotated it first.
      if (rotated.length === 0) throw new LostRace();
    }
    const before = at(forgetBefore);
    await tx`
      DELETE FROM link_tokens
      WHERE grant_id = ${grantId}
        AND (expires_at < ${before}::timestamptz OR (rotated_at < ${before}::timestamptz AND kind <> 'refresh'))
    `;
    await insertTokens(tx, grantId, tokens);
    return "ok" as const;
  }).catch((error: unknown) => {
    if (error instanceof LostRace) return "race" as const;
    throw error;
  });
}

async function deleteToken(sql: SQL, ...[tokenHash]: Args<"deleteToken">) {
  await sql`DELETE FROM link_tokens WHERE token_hash = ${tokenHash}`;
}

async function revokeGrant(sql: SQL, ...[grantId, by, now]: Args<"revokeGrant">) {
  return sql.begin(async (tx) => {
    const [grant] = await tx`SELECT revoked_at FROM link_grants WHERE id = ${grantId} FOR UPDATE`;
    if (!grantIsLive(grant)) return false;
    await revoke(tx, grantId, by, at(now));
    return true;
  });
}

async function usageRecords(sql: SQL, ...[grantId, { since, until, requestId }]: Args<"usageRecords">) {
  const rows = await sql`
    SELECT r.status, u.model, u.thinking, u.tags,
      u.input_tokens, u.output_tokens, u.cache_read_tokens, u.cache_write_tokens
    FROM link_usage u
    JOIN routing_requests r ON r.id = u.routing_request_id
    WHERE u.grant_id = ${grantId}
      ${requestId === undefined ? sql`` : sql`AND r.request_id = ${requestId}`}
      ${since === undefined ? sql`` : sql`AND u.received_at >= ${since.toISOString()}::timestamptz`}
      ${until === undefined ? sql`` : sql`AND u.received_at < ${until.toISOString()}::timestamptz`}
  `;
  return rows.map((row: Record<string, any>) => ({
    status: row.status,
    model: row.model,
    thinking: row.thinking,
    tags: row.tags,
    inputTokens: Number(row.input_tokens),
    outputTokens: Number(row.output_tokens),
    cacheReadTokens: Number(row.cache_read_tokens),
    cacheWriteTokens: Number(row.cache_write_tokens),
  }));
}

async function grants(sql: SQL, ...[subject]: Args<"grants">) {
  const rows = await sql`
    SELECT ${sql.unsafe(GRANT_COLUMNS)}
    FROM link_grants g JOIN link_apps a ON a.id = g.app_id
    WHERE g.revoked_at IS NULL
      ${subject === null ? sql`` : sql`AND g.user_id = ${subject}`}
    ORDER BY g.created_at ASC, g.id ASC
  `;
  return rows.map(grantFrom);
}

async function grant(sql: SQL, ...[grantId]: Args<"grant">) {
  const [row] = await sql`
    SELECT ${sql.unsafe(GRANT_COLUMNS)}
    FROM link_grants g JOIN link_apps a ON a.id = g.app_id
    WHERE g.id = ${grantId} AND g.revoked_at IS NULL
  `;
  return row ? grantFrom(row) : null;
}

async function saveGrant(sql: SQL, ...[request]: Args<"saveGrant">) {
  return sql.begin(async (tx) => {
    const fields = {
      credential_ids: json(request.credentialIds),
      budget: json(budgetJson(request.budget)),
      credential_limits: json(limitsJson(request.limits)),
      code_hash: request.codeHash,
      code_challenge: request.codeChallenge,
      redirect_uri: request.redirectUri,
      code_expires_at: at(request.codeExpiresAt),
    };
    if (request.grantId !== undefined) {
      // Only the user's live grant of this app is updated in place; its tokens keep working.
      const [grant] = await tx`
        SELECT id FROM link_grants
        WHERE id = ${request.grantId} AND user_id = ${request.subject}
          AND app_id = ${request.clientId} AND revoked_at IS NULL
        FOR UPDATE
      `;
      if (!grant) return null;
      await tx`
        UPDATE link_grants SET
          credential_ids = ${fields.credential_ids}::jsonb,
          budget = ${fields.budget}::jsonb,
          credential_limits = ${fields.credential_limits}::jsonb,
          code_hash = ${fields.code_hash},
          code_challenge = ${fields.code_challenge},
          redirect_uri = ${fields.redirect_uri},
          code_expires_at = ${fields.code_expires_at}::timestamptz
        WHERE id = ${grant.id}
      `;
      return grant.id as string;
    }
    const organizationId = await personalOrganizationId(tx, request.subject);
    if (organizationId === null) return null;
    const grantId = newId("lgr");
    await tx`
      INSERT INTO link_grants (
        id, app_id, user_id, organization_id, credential_ids, budget, credential_limits,
        code_hash, code_challenge, redirect_uri, code_expires_at, created_at, save_history
      ) VALUES (
        ${grantId}, ${request.clientId}, ${request.subject}, ${organizationId},
        ${fields.credential_ids}::jsonb, ${fields.budget}::jsonb, ${fields.credential_limits}::jsonb,
        ${fields.code_hash}, ${fields.code_challenge}, ${fields.redirect_uri},
        ${fields.code_expires_at}::timestamptz, ${at(request.now)}::timestamptz, false
      )
    `;
    return grantId;
  });
}

async function createEndpoint(sql: SQL, ...[request]: Args<"createEndpoint">) {
  return sql.begin(async (tx) => {
    const organizationId = await personalOrganizationId(tx, request.subject);
    if (organizationId === null) throw noPersonalOrganization();
    const now = at(request.now);
    // The built-in personal app, made the first time anyone needs it.
    await tx`
      INSERT INTO link_apps (id, name, redirect_uris, created_at)
      VALUES (${LINK_PERSONAL_CLIENT_ID}, 'Personal Endpoint', '[]'::jsonb, ${now}::timestamptz)
      ON CONFLICT (id) DO NOTHING
    `;
    const grantId = newId("lgr");
    await tx`
      INSERT INTO link_grants (
        id, app_id, user_id, organization_id, credential_ids, credential_limits, name, created_at, save_history
      ) VALUES (
        ${grantId}, ${LINK_PERSONAL_CLIENT_ID}, ${request.subject}, ${organizationId},
        ${json(request.credentialIds)}::jsonb, ${json(limitsJson(request.limits))}::jsonb,
        ${request.name}, ${now}::timestamptz, false
      )
    `;
    await insertTokens(tx, grantId, [request.key]);
    return grantId;
  });
}

async function updateGrant(sql: SQL, ...[grantId, change]: Args<"updateGrant">) {
  return sql.begin(async (tx) => {
    const [grant] = await tx`SELECT revoked_at FROM link_grants WHERE id = ${grantId} FOR UPDATE`;
    if (!grantIsLive(grant)) return false;
    if (change.credentialIds !== undefined) {
      await tx`UPDATE link_grants SET credential_ids = ${json(change.credentialIds)}::jsonb WHERE id = ${grantId}`;
    }
    if (change.budget !== undefined) {
      await tx`UPDATE link_grants SET budget = ${json(budgetJson(change.budget))}::jsonb WHERE id = ${grantId}`;
    }
    if (change.limits !== undefined) {
      await tx`UPDATE link_grants SET credential_limits = ${json(limitsJson(change.limits))}::jsonb WHERE id = ${grantId}`;
    }
    if (change.name !== undefined) {
      await tx`UPDATE link_grants SET name = ${change.name} WHERE id = ${grantId}`;
    }
    return true;
  });
}

async function budgetUses(sql: SQL, ...[grantId, since]: Args<"budgetUses">) {
  const rows = await sql`
    SELECT ${sql.unsafe(micros("received_at"))} AS at,
      input_tokens, output_tokens, cache_read_tokens, cache_write_tokens,
      cost_usd::text AS cost_usd, credential_id
    FROM link_usage
    WHERE grant_id = ${grantId} AND received_at > ${at(since)}::timestamptz
    ORDER BY received_at ASC
  `;
  return rows.map((row: Record<string, any>) => ({
    at: new Date(milliseconds(row.at)!),
    inputTokens: Number(row.input_tokens),
    outputTokens: Number(row.output_tokens),
    cacheReadTokens: Number(row.cache_read_tokens),
    cacheWriteTokens: Number(row.cache_write_tokens),
    costUsd: row.cost_usd === null ? 0 : Number(row.cost_usd),
    credentialId: row.credential_id,
  }));
}

class LostRace extends Error {}

// A locked grant row may take new tokens or changes only while it exists unrevoked.
export function grantIsLive(grant: { revoked_at: unknown } | undefined): boolean {
  return grant !== undefined && grant.revoked_at === null;
}

function noPersonalOrganization(): HttpError {
  return new HttpError(400, "You have no personal organization to route in.", "invalid_request");
}

// Whether the grant's organization still exists with its user in it.
const USABLE = `EXISTS (
  SELECT 1 FROM organizations o
  JOIN organization_memberships m ON m.organization_id = o.id AND m.user_id = g.user_id
  WHERE o.id = g.organization_id AND o.deleted_at IS NULL
)`;

const GRANT_COLUMNS = `g.id, g.app_id, coalesce(g.name, a.name) AS app_name, g.user_id, g.credential_ids,
  replace(to_char(g.created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'), '.000000Z', 'Z') AS created_at,
  g.budget, g.credential_limits`;

// A timestamptz as integer microseconds since the epoch, in text so no precision is lost.
function micros(column: string): string {
  return `(extract(epoch from ${column}) * 1000000)::bigint::text`;
}

// Epoch milliseconds as the control plane rounded them: Python's round(), half to even.
function milliseconds(value: string | null): number | null {
  if (value === null) return null;
  const micro = BigInt(value);
  let ms = micro / 1000n;
  let rest = micro % 1000n;
  if (rest < 0n) {
    ms -= 1n;
    rest += 1000n;
  }
  if (rest > 500n || (rest === 500n && ms % 2n !== 0n)) ms += 1n;
  return Number(ms);
}

async function personalOrganizationId(sql: SQL, userId: string): Promise<string | null> {
  const [row] = await sql`
    SELECT id FROM organizations WHERE personal_owner_user_id = ${userId} AND deleted_at IS NULL
  `;
  return row ? row.id : null;
}

async function insertTokens(sql: SQL, grantId: string, tokens: readonly LinkTokenIssue[]): Promise<void> {
  for (const token of tokens) {
    await sql`
      INSERT INTO link_tokens (token_hash, grant_id, kind, expires_at, pins, tags)
      VALUES (
        ${token.tokenHash}, ${grantId}, ${token.kind},
        ${token.expiresAt === null ? null : at(token.expiresAt)}::timestamptz,
        ${json(token.pins ?? null)}::jsonb, ${json(token.tags ?? null)}::jsonb
      )
    `;
  }
}

// End a grant: its code and refresh tokens go; the rest stop working.
async function revoke(sql: SQL, grantId: string, by: string, now: string): Promise<void> {
  await sql`UPDATE link_grants SET revoked_at = ${now}::timestamptz, revoked_by = ${by}, code_hash = NULL WHERE id = ${grantId}`;
  await sql`DELETE FROM link_tokens WHERE grant_id = ${grantId} AND kind = 'refresh'`;
}

// An epoch-milliseconds time as a timestamptz parameter.
function at(milliseconds: number): string {
  return new Date(milliseconds).toISOString();
}

// JSON text for a jsonb parameter; null stays SQL NULL.
function json(value: unknown): string | null {
  return value === null ? null : JSON.stringify(value);
}

// Stored shortest window first; an empty budget is none.
function budgetJson(budget: readonly LinkBudget[]) {
  const sorted = [...budget].sort((a, b) => a.windowMinutes - b.windowMinutes || a.maxTokens - b.maxTokens);
  return sorted.length === 0 ? null : budgetBody(sorted);
}

function limitsJson(limits: readonly LinkLimit[]) {
  return limits.length === 0 ? null : limitsBody(limits);
}

// A stored budget, shortest window first. An entry without `max_tokens` (a
// share-of-plan limit from before token caps) is no limit.
function budgetFrom(value: unknown): LinkBudget[] {
  return ((value ?? []) as Array<Record<string, unknown>>)
    .filter((entry) => "max_tokens" in entry)
    .map((entry) => ({ windowMinutes: Math.trunc(Number(entry.window_minutes)), maxTokens: Math.trunc(Number(entry.max_tokens)) }))
    .sort((a, b) => a.windowMinutes - b.windowMinutes || a.maxTokens - b.maxTokens);
}

// Stored limits: each entry's `max_percent` or `monthly_usd`.
function limitsFrom(value: unknown): LinkLimit[] {
  const limits = ((value ?? []) as Array<Record<string, unknown>>).flatMap((entry) =>
    (["max_percent", "monthly_usd"] as const)
      .filter((field) => entry[field] != null)
      .map((field) => ({ credential_id: String(entry.credential_id), [field]: Number(entry[field]) })));
  const parsed = validLimits(limits);
  if (parsed === null) throw new Error("Stored Dari Link limits are malformed.");
  return parsed;
}

function pinsFrom(value: unknown): LinkPin[] {
  return ((value ?? []) as Array<Record<string, unknown>>).map((pin) => ({
    model: String(pin.model),
    thinking: typeof pin.thinking === "string" ? pin.thinking : null,
  }));
}

function grantFrom(row: Record<string, any>): LinkGrantRecord {
  return {
    id: row.id,
    clientId: row.app_id,
    appName: row.app_name,
    subject: row.user_id,
    credentialIds: [...row.credential_ids],
    createdAt: row.created_at,
    budget: budgetFrom(row.budget),
    limits: limitsFrom(row.credential_limits),
  };
}
