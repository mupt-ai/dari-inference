import { createHash } from "node:crypto";
import type { SQL } from "bun";
import { isRecord } from "@mupt-ai/dari-router/policy-engine";
import type { SubscriptionOAuthProvider } from "@mupt-ai/dari-gateway/providers/subscription_limits";
import { refreshOAuth, type OAuthFetch, type OAuthTokens } from "@mupt-ai/dari-gateway/self_host/subscriptions/oauth";

import type { CredentialCipher } from "../credentials/cipher";
import type { RoutingDb } from "../db/client";

/**
 * Users' connected subscriptions (`organization_credentials` rows with
 * `scope = 'user'` and `credential_kind = 'oauth'`), read and written the way
 * the control plane's `credentials.py` and `organization_credentials.py` do:
 * which plan serves, holds at a usage limit, reported usage, and access
 * tokens refreshed under a row lock and re-encrypted for Python to read.
 *
 * The file has two kinds of function. Rules are pure: they take rows that
 * are already loaded and a clock, and decide. Store intents run one piece of
 * SQL each (or one locked transaction) and call the rules in between. Callers
 * outside this file never write SQL.
 *
 * Times are integer microseconds since the epoch, as Postgres stores them:
 * Bun's `Date` would drop the microseconds that order connections.
 */

export type SubscriptionRow = {
  id: string;
  oauthProvider: SubscriptionOAuthProvider;
  ciphertext: string;
  kmsKeyName: string;
  createdAt: number;
  activatedAt: number | null;
  unavailableUntil: number | null;
  modelHolds: Record<string, { until: string; reason: string }>;
  safeMetadata: Record<string, unknown>;
  label: string | null;
  lastUsedAt: number | null;
};

/** The parts of a usage report the store keeps. */
export type UsageWindow = { modelFamily: string | null; minutes: number; utilization: number; resetsAt: number };
export type Usage = { utilization: number; resetsAt: number; windows: UsageWindow[] };

export type SubscriptionHoldResult = {
  updated: boolean;
  nextAvailable: boolean;
  // The subscription the hold landed on.
  credentialId: string | null;
};

/** What a token refresh needs: the provider calls and the row's encryption. */
export type SubscriptionAccessDeps = {
  cipher: CredentialCipher;
  fetch: OAuthFetch;
};

export type SubscriptionAccess = {
  credentialId: string;
  accessToken: string;
  accountId: string | null;
};

type StoredCredential = {
  provider: SubscriptionOAuthProvider;
  accessToken: string;
  refreshToken: string;
  expiresAt: number;
  accountId: string | null;
};

type StoredCiphertext = { oauthProvider: SubscriptionOAuthProvider; ciphertext: string; kmsKeyName: string };

const REFRESH_MARGIN_US = 5 * 60 * 1e6;
const LAST_USED_INTERVAL_US = 5 * 60 * 1e6;
const CODEX_ACCOUNT_CLAIM = "https://api.openai.com/auth";
const CLAUDE_PROFILE_URL = "https://api.anthropic.com/api/oauth/profile";
const CLAUDE_PLANS: Record<string, string> = {
  claude_pro: "Pro",
  claude_max: "Max",
  claude_team: "Team",
  claude_enterprise: "Enterprise",
};

// One refresh per credential at a time in this process: providers rotate
// refresh tokens, so a second refresh with the same token would fail.
const refreshes = new Map<string, Promise<SubscriptionAccess>>();

// ---------------------------------------------------------------------------
// Rules (pure)
// ---------------------------------------------------------------------------

export function nowUs(): number {
  return Date.now() * 1000;
}

function json(value: unknown): Record<string, any> {
  const parsed = typeof value === "string" ? JSON.parse(value) : value;
  return isRecord(parsed) ? parsed : {};
}

/** The hold's end while it has not passed. */
export function activeUnavailableUntil(row: SubscriptionRow, now = nowUs()): number | null {
  return row.unavailableUntil !== null && row.unavailableUntil > now ? row.unavailableUntil : null;
}

/** The subscription's per-model holds that have not reset: model to end (µs). */
export function activeModelHolds(row: SubscriptionRow, now = nowUs()): Map<string, number> {
  const holds = new Map<string, number>();
  for (const [model, hold] of Object.entries(row.modelHolds)) {
    const until = parseIsoUs(hold.until);
    if (until > now) holds.set(model, until);
  }
  return holds;
}

function ordered(rows: SubscriptionRow[]): SubscriptionRow[] {
  return [...rows].sort((a, b) => a.createdAt - b.createdAt || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
}

function currentSubscription(rows: SubscriptionRow[]): SubscriptionRow | null {
  const sorted = ordered(rows);
  let current: SubscriptionRow | null = null;
  for (const row of sorted) {
    if (row.activatedAt !== null && (current === null || row.activatedAt > current.activatedAt!)) current = row;
  }
  return current ?? sorted[0] ?? null;
}

/**
 * The subscription routing uses now, or null when every one is held. The
 * most recently activated one stays in use until it is held; then the next
 * in connection order (wrapping) takes over. With `model`, plans holding that
 * model are skipped.
 */
export function activeUserSubscription(rows: SubscriptionRow[], model?: string, now = nowUs()): SubscriptionRow | null {
  const sorted = ordered(rows);
  const current = currentSubscription(sorted);
  if (current === null) return null;
  const start = sorted.indexOf(current);
  for (let offset = 0; offset < sorted.length; offset++) {
    const candidate = sorted[(start + offset) % sorted.length]!;
    if (activeUnavailableUntil(candidate, now) === null
      && (model === undefined || !activeModelHolds(candidate, now).has(model))) {
      return candidate;
    }
  }
  return null;
}

/** Whether a report's hold target is the named subscription, the newest hold, or else the active one. */
export function holdTarget(rows: SubscriptionRow[], credentialId: string | undefined, now = nowUs()): SubscriptionRow | null {
  if (credentialId !== undefined) return rows.find((candidate) => candidate.id === credentialId) ?? null;
  // Older routing backends cannot name the exhausted credential. A
  // repeated report extends the newest hold instead of exhausting the
  // active failover target.
  const held = rows.filter((candidate) => activeUnavailableUntil(candidate, now) !== null);
  if (held.length === 0) return activeUserSubscription(rows, undefined, now);
  return held.reduce((best, candidate) => (candidate.unavailableUntil! > best.unavailableUntil! ? candidate : best));
}

/** Whether activating `selected` writes: it is unset, or another subscription is the current one. */
function needsActivation(rows: SubscriptionRow[], selected: SubscriptionRow): boolean {
  return selected.activatedAt === null || selected !== currentSubscription(rows);
}

/** Whether any of a Link grant's granted subscriptions can serve now. */
export function grantHasAvailable(rows: SubscriptionRow[], granted: Set<string>, now: number): boolean {
  return rows.some((row) => granted.has(row.id) && (row.unavailableUntil === null || row.unavailableUntil <= now));
}

/** The credential ids a Link grant covers, from its `credential_ids` JSON. */
export function grantCredentialIds(value: unknown): Set<string> {
  const parsed = typeof value === "string" ? JSON.parse(value) : value;
  return new Set(Array.isArray(parsed) ? parsed.filter((id): id is string => typeof id === "string") : []);
}

/**
 * The `model_holds` JSON after one model is held until `until`. Holds that
 * passed are dropped; a hold only grows, so a later or concurrent report with an
 * earlier reset never shortens a longer one.
 */
export function modelHoldsWith(
  stored: unknown,
  model: string,
  until: Date,
  reason: string,
  now: number,
): Record<string, { until: string; reason: string }> {
  const holds: Record<string, { until: string; reason: string }> = {};
  for (const [held, hold] of Object.entries(json(stored))) {
    if (parseIsoUs(hold.until) > now) holds[held] = { until: hold.until, reason: hold.reason };
  }
  const current = holds[model];
  if (current === undefined || until.getTime() * 1000 > parseIsoUs(current.until)) {
    holds[model] = { until: pythonIso(until), reason };
  }
  return holds;
}

function windowKey(window: UsageWindow): string {
  return `${window.modelFamily ?? ""}\u0000${window.minutes}`;
}

/** Usage from reported windows, dropping any already reset; null if none run. */
export function usageFromWindows(windows: UsageWindow[], now: number): Usage | null {
  const running = windows
    .filter((window) => window.resetsAt > now)
    .sort((a, b) => a.minutes - b.minutes || (a.modelFamily ?? "").localeCompare(b.modelFamily ?? ""));
  if (running.length === 0) return null;
  let binding: UsageWindow | null = null;
  for (const window of running) {
    if (window.modelFamily === null && (binding === null || window.utilization > binding.utilization)) binding = window;
  }
  return {
    utilization: binding ? binding.utilization : 0,
    resetsAt: binding ? binding.resetsAt : running[0]!.resetsAt,
    windows: running,
  };
}

/** The last reported usage of every window that has not reset (`current_subscription_usage`). */
export function currentUsage(metadata: Record<string, unknown>, now: number): Usage | null {
  const utilization = Number(metadata.usage_utilization);
  if (metadata.usage_utilization === undefined || metadata.usage_resets_at === undefined || Number.isNaN(utilization)) {
    return null;
  }
  const resetsAt = parseIsoUs(String(metadata.usage_resets_at));
  if (Number.isNaN(resetsAt)) return null;
  const reported: unknown = JSON.parse(typeof metadata.usage_windows === "string" ? metadata.usage_windows : "[]");
  if (!Array.isArray(reported) || reported.length === 0) {
    return resetsAt <= now ? null : { utilization, resetsAt, windows: [] };
  }
  return usageFromWindows(
    reported.filter(isRecord).map((item) => ({
      modelFamily: typeof item.model_family === "string" ? item.model_family : null,
      minutes: Math.trunc(Number(item.minutes)),
      utilization: Number(item.utilization),
      resetsAt: parseIsoUs(String(item.resets_at)),
    })),
    now,
  );
}

/**
 * The `safe_metadata` keys one usage report writes. Windows the report leaves
 * out keep their last reading until they reset.
 */
export function usagePatch(storedMetadata: unknown, report: Usage, now: number): Record<string, string> {
  let usage = report;
  if (report.windows.length > 0) {
    const previous = currentUsage(json(storedMetadata), now);
    const reported = new Set(report.windows.map((window) => windowKey(window)));
    const retained = (previous?.windows ?? []).filter((window) => !reported.has(windowKey(window)));
    usage = usageFromWindows([...retained, ...report.windows], now) ?? usage;
  }
  return usageMetadata(usage, now);
}

/** The `safe_metadata` keys that store one reading, formatted as Python writes them. */
function usageMetadata(usage: Usage, observedAt: number): Record<string, string> {
  const windows = usage.windows.map((window) => [
    ...(window.modelFamily ? [`"model_family": ${JSON.stringify(window.modelFamily)}`] : []),
    `"minutes": ${window.minutes}`,
    `"utilization": ${pythonFloat(Math.round(window.utilization * 10_000) / 10_000)}`,
    `"resets_at": ${JSON.stringify(pythonIsoUs(window.resetsAt))}`,
  ].join(", "));
  return {
    usage_utilization: usage.utilization.toFixed(4),
    usage_resets_at: pythonIsoUs(usage.resetsAt),
    usage_windows: `[${windows.map((window) => `{${window}}`).join(", ")}]`,
    usage_observed_at: pythonIsoUs(observedAt),
  };
}

function isFresh(credential: StoredCredential, now: number): boolean {
  return credential.expiresAt > now + REFRESH_MARGIN_US;
}

/** `deserialize_subscription_oauth_credential`, checked against the row's provider. */
export function storedCredential(provider: SubscriptionOAuthProvider, plaintext: string): StoredCredential {
  const invalid = () => new Error("Stored subscription credential is invalid.");
  let payload: unknown;
  try {
    payload = JSON.parse(plaintext);
  } catch {
    throw invalid();
  }
  if (!isRecord(payload) || payload.version !== 1) throw invalid();
  const keys = Object.keys(payload).sort().join(",");
  if (keys !== "access_token,account_id,expires_at,provider,refresh_token,version") throw invalid();
  const { access_token, refresh_token, expires_at, account_id, provider: storedProvider } = payload;
  if (typeof access_token !== "string" || !access_token) throw invalid();
  if (typeof refresh_token !== "string" || !refresh_token) throw invalid();
  if (typeof expires_at !== "number" || typeof storedProvider !== "string") throw invalid();
  if (account_id !== null && typeof account_id !== "string") throw invalid();
  if (storedProvider !== provider) {
    throw new Error("Stored subscription credential provider does not match its metadata.");
  }
  return {
    provider: storedProvider as SubscriptionOAuthProvider,
    accessToken: access_token,
    refreshToken: refresh_token,
    expiresAt: expires_at * 1e6,
    accountId: account_id,
  };
}

/** `serialize_subscription_oauth_credential`: sorted keys, compact, `expires_at` in float seconds. */
export function serializeCredential(tokens: OAuthTokens): string {
  return `{"access_token":${JSON.stringify(tokens.accessToken)},"account_id":${JSON.stringify(tokens.accountId)},`
    + `"expires_at":${pythonFloat(tokens.expiresAt.getTime() / 1000)},"provider":${JSON.stringify(tokens.provider)},`
    + `"refresh_token":${JSON.stringify(tokens.refreshToken)},"version":1}`;
}

/** The display-only account details a refresh carries from the tokens alone (`safe_metadata()`). */
function tokenMetadata(tokens: OAuthTokens): Record<string, string> {
  const metadata: Record<string, string> = {};
  if (tokens.accountEmail) metadata.account_email = tokens.accountEmail;
  if (tokens.provider === "openai_codex") {
    const auth = jwtClaims(tokens.accessToken)?.[CODEX_ACCOUNT_CLAIM];
    if (isRecord(auth)) {
      const plan = auth.chatgpt_plan_type;
      if (typeof plan === "string" && plan) metadata.plan = pythonTitle(plan);
      const renews = paidThrough(auth.chatgpt_subscription_active_until);
      if (renews !== null) metadata.renews_at = renews;
    }
  }
  return metadata;
}

/** The Claude Code plan named by the profile's organization type, when it is one we know. */
function claudePlan(profile: unknown): string | undefined {
  const organization = isRecord(profile) ? profile.organization : undefined;
  const type = isRecord(organization) ? organization.organization_type : undefined;
  return typeof type === "string" ? CLAUDE_PLANS[type] : undefined;
}

function jwtClaims(token: string): Record<string, unknown> | null {
  const part = token.split(".")[1];
  if (!part) return null;
  try {
    const claims: unknown = JSON.parse(Buffer.from(part, "base64url").toString("utf8"));
    return isRecord(claims) ? claims : null;
  } catch {
    return null;
  }
}

function paidThrough(value: unknown): string | null {
  let time: number | null = null;
  if (typeof value === "string" && value) time = parseIsoUs(value);
  else if (typeof value === "number") time = value * 1e6;
  return time === null || Number.isNaN(time) ? null : pythonIsoUs(time);
}

// Python's str.title(): every letter after a non-letter is upper-cased.
function pythonTitle(value: string): string {
  return value.toLowerCase().replace(/(^|[^a-z])([a-z])/g, (_, before: string, letter: string) => before + letter.toUpperCase());
}

/** Parses an ISO timestamp (microseconds kept; no offset means UTC, as `normalize_utc` reads it) to µs. */
export function parseIsoUs(value: string): number {
  const match = /^(.*T\d{2}:\d{2}:\d{2})(?:\.(\d{1,6}))?(Z|[+-]\d{2}:?\d{2})?$/.exec(value.trim());
  if (!match) return NaN;
  const seconds = Date.parse(`${match[1]}${match[3] ?? "Z"}`);
  return seconds * 1000 + Number((match[2] ?? "").padEnd(6, "0"));
}

/** `datetime.isoformat()` of a UTC time: `+00:00`, microseconds only when not zero. */
export function pythonIsoUs(value: number): string {
  const micros = Math.round(value);
  const base = new Date(Math.floor(micros / 1e6) * 1000).toISOString().slice(0, 19);
  const fraction = micros % 1_000_000;
  return `${base}${fraction === 0 ? "" : `.${String(fraction).padStart(6, "0")}`}+00:00`;
}

export function pythonIso(value: Date): string {
  return pythonIsoUs(value.getTime() * 1000);
}

// Python writes a float with a decimal point even when it is whole.
function pythonFloat(value: number): string {
  return Number.isInteger(value) ? `${value}.0` : String(value);
}

// ---------------------------------------------------------------------------
// Store (SQL)
// ---------------------------------------------------------------------------

/**
 * Runs a write that may wait on a row the control plane locks while it
 * refreshes a token across its provider call (usually about a second). The
 * pool's one-second lock timeout would fail a usage-limit failover then, so
 * these writes wait up to five seconds instead; nothing else is held while
 * they do.
 */
async function patiently<T>(sql: SQL, use: (tx: SQL) => Promise<T>): Promise<T> {
  return await sql.begin(async (tx) => {
    await tx`SET LOCAL lock_timeout = '5s'`;
    await tx`SET LOCAL statement_timeout = '6s'`;
    return await use(tx);
  });
}

function us(column: string): string {
  return `floor(extract(epoch FROM ${column}) * 1000000)::float8`;
}

const SELECT_ROW = `
  SELECT id, oauth_provider, ciphertext, kms_key_name, model_holds, safe_metadata, label,
    ${us("created_at")} AS created_at, ${us("subscription_activated_at")} AS activated_at,
    ${us("unavailable_until")} AS unavailable_until, ${us("last_used_at")} AS last_used_at
  FROM organization_credentials`;

type RawRow = {
  id: string;
  oauth_provider: SubscriptionOAuthProvider;
  ciphertext: string;
  kms_key_name: string;
  model_holds: unknown;
  safe_metadata: unknown;
  label: string | null;
  created_at: number;
  activated_at: number | null;
  unavailable_until: number | null;
  last_used_at: number | null;
};

function toRow(raw: RawRow): SubscriptionRow {
  return {
    id: raw.id,
    oauthProvider: raw.oauth_provider,
    ciphertext: raw.ciphertext,
    kmsKeyName: raw.kms_key_name,
    createdAt: Number(raw.created_at),
    activatedAt: raw.activated_at === null ? null : Number(raw.activated_at),
    unavailableUntil: raw.unavailable_until === null ? null : Number(raw.unavailable_until),
    modelHolds: json(raw.model_holds),
    safeMetadata: json(raw.safe_metadata),
    label: raw.label,
    lastUsedAt: raw.last_used_at === null ? null : Number(raw.last_used_at),
  };
}

/**
 * A plan's name, as Activity shows the request it served: the user's label,
 * else its account's email; null when it has neither.
 */
export function subscriptionAccount(row: SubscriptionRow): string | null {
  const email = row.safeMetadata.account_email;
  return row.label || (typeof email === "string" && email ? email : null);
}

/** One user's connected subscriptions for a provider, in connection order. */
export async function liveUserSubscriptions(
  sql: SQL,
  userId: string,
  provider: SubscriptionOAuthProvider,
): Promise<SubscriptionRow[]> {
  const rows = (await sql.unsafe(
    `${SELECT_ROW}
     WHERE scope = 'user' AND owner_user_id = $1 AND credential_kind = 'oauth'
       AND oauth_provider = $2 AND deleted_at IS NULL
     ORDER BY created_at ASC, id ASC`,
    [userId, provider],
  )) as RawRow[];
  return rows.map(toRow);
}

/**
 * The accounts a user's hosted subscriptions hold, for a gateway's check before
 * it connects a sign-in: the provider, the account identity (inside the
 * encrypted bundle), the email, the plan's name, and when it was connected
 * (a sign-in that revives a name connects anew). No tokens leave this function.
 */
export async function liveUserAccounts(
  sql: SQL,
  userId: string,
  cipher: CredentialCipher,
): Promise<Array<{ provider: SubscriptionOAuthProvider; accountId: string | null; accountEmail: string | null; name: string; connectedAt: Date }>> {
  const rows = (await sql`
    SELECT name, oauth_provider, ciphertext, kms_key_name, safe_metadata, created_at
    FROM organization_credentials
    WHERE scope = 'user' AND owner_user_id = ${userId} AND credential_kind = 'oauth' AND deleted_at IS NULL
    ORDER BY created_at ASC, id ASC
  `) as Array<{ name: string; oauth_provider: SubscriptionOAuthProvider; ciphertext: string; kms_key_name: string; safe_metadata: unknown; created_at: Date }>;
  return await Promise.all(rows.map(async (row) => {
    // A plan that cannot be decrypted still counts by its email, and does not
    // block the check for the user's other plans.
    let accountId: string | null = null;
    try {
      accountId = storedCredential(row.oauth_provider, await cipher.decrypt(row.ciphertext, row.kms_key_name)).accountId;
    } catch (error) {
      console.error("subscription account read failed", row.name, error instanceof Error ? error.message : String(error));
    }
    const email = json(row.safe_metadata).account_email;
    return {
      provider: row.oauth_provider,
      accountId,
      accountEmail: typeof email === "string" && email ? email : null,
      name: row.name,
      connectedAt: new Date(row.created_at),
    };
  }));
}

/** A live Link grant's owner and granted credential ids, or null when unknown or revoked. */
async function selectActiveLinkGrant(sql: SQL, grantId: string): Promise<{ userId: string; credentialIds: unknown } | null> {
  const [grant] = (await sql`
    SELECT user_id, credential_ids FROM link_grants WHERE id = ${grantId} AND revoked_at IS NULL
  `) as Array<{ user_id: string; credential_ids: unknown }>;
  return grant ? { userId: grant.user_id, credentialIds: grant.credential_ids } : null;
}

/** A live Link grant of this user, whose organization is live and whose user is still a member. */
async function selectMemberLinkGrant(sql: SQL, grantId: string, userId: string): Promise<{ credentialIds: unknown } | null> {
  const [grant] = (await sql`
    SELECT g.credential_ids
    FROM link_grants g
    JOIN organizations o ON o.id = g.organization_id AND o.deleted_at IS NULL
    JOIN organization_memberships m ON m.organization_id = g.organization_id AND m.user_id = g.user_id
    WHERE g.id = ${grantId} AND g.revoked_at IS NULL AND g.user_id = ${userId}
  `) as Array<{ credential_ids: unknown }>;
  return grant ? { credentialIds: grant.credential_ids } : null;
}

async function setSubscriptionActivated(sql: SQL, credentialId: string, at: Date): Promise<void> {
  await patiently(sql, (tx) => tx`UPDATE organization_credentials SET subscription_activated_at = ${at.toISOString()}::timestamptz WHERE id = ${credentialId}`);
}

/**
 * Grow one subscription's hold to `until` and return the hold that is stored
 * after it, whether this one or a longer concurrent one won.
 */
async function growUnavailableHold(
  sql: SQL,
  credentialId: string,
  until: Date,
  reason: string | null,
): Promise<{ unavailableUntil: number | null } | undefined> {
  const [stored] = (await patiently(sql, async (tx) => {
    await tx`
      UPDATE organization_credentials
      SET unavailable_until = ${until.toISOString()}::timestamptz,
          unavailable_reason = coalesce(${reason}, unavailable_reason)
      WHERE id = ${credentialId}
        AND (unavailable_until IS NULL OR unavailable_until <= now() OR unavailable_until < ${until.toISOString()}::timestamptz)
    `;
    return await tx`
      SELECT floor(extract(epoch FROM unavailable_until) * 1000000)::float8 AS unavailable_until
      FROM organization_credentials WHERE id = ${credentialId}
    `;
  })) as Array<{ unavailable_until: number | null }>;
  if (stored === undefined) return undefined;
  return { unavailableUntil: stored.unavailable_until === null ? null : Number(stored.unavailable_until) };
}

async function clearUnavailableHold(sql: SQL, credentialId: string): Promise<void> {
  await patiently(sql, (tx) => tx`UPDATE organization_credentials SET unavailable_until = NULL, unavailable_reason = NULL WHERE id = ${credentialId}`);
}

/** Hold one model on one subscription under its row lock (`model_holds` via `modelHoldsWith`). */
async function holdModel(sql: SQL, credentialId: string, model: string, until: Date, reason: string): Promise<void> {
  await patiently(sql, async (tx) => {
    const [locked] = (await tx`
      SELECT model_holds FROM organization_credentials WHERE id = ${credentialId} FOR UPDATE
    `) as Array<{ model_holds: unknown }>;
    const holds = modelHoldsWith(locked?.model_holds, model, until, reason, nowUs());
    await tx`UPDATE organization_credentials SET model_holds = ${JSON.stringify(holds)}::jsonb WHERE id = ${credentialId}`;
  });
}

/**
 * Store one usage report under the row lock, so neither write drops the other's
 * metadata keys. False when the subscription is not this user's.
 */
async function recordUsageMetadata(sql: SQL, args: { userId: string; credentialId: string; usage: Usage }): Promise<boolean> {
  return await patiently(sql, async (tx) => {
    const [locked] = (await tx`
      SELECT safe_metadata FROM organization_credentials
      WHERE id = ${args.credentialId} AND scope = 'user' AND owner_user_id = ${args.userId}
        AND credential_kind = 'oauth' AND deleted_at IS NULL
      FOR UPDATE
    `) as Array<{ safe_metadata: unknown }>;
    if (!locked) return false;
    const patch = usagePatch(locked.safe_metadata, args.usage, nowUs());
    await tx`
      UPDATE organization_credentials
      SET safe_metadata = safe_metadata || ${JSON.stringify(patch)}::jsonb
      WHERE id = ${args.credentialId}
    `;
    return true;
  });
}

async function stampLastUsed(sql: SQL, credentialId: string, at: Date): Promise<void> {
  // Best effort: a row locked by a refresh elsewhere is skipped, not waited on.
  await sql`
    UPDATE organization_credentials SET last_used_at = ${at.toISOString()}::timestamptz
    WHERE id = (SELECT id FROM organization_credentials WHERE id = ${credentialId} FOR UPDATE SKIP LOCKED)
  `;
}

async function selectStoredCiphertext(sql: SQL, credentialId: string): Promise<StoredCiphertext | null> {
  const [stored] = (await sql`
    SELECT oauth_provider, ciphertext, kms_key_name FROM organization_credentials
    WHERE id = ${credentialId} AND deleted_at IS NULL
  `) as Array<{ oauth_provider: SubscriptionOAuthProvider; ciphertext: string; kms_key_name: string }>;
  if (!stored) return null;
  return { oauthProvider: stored.oauth_provider, ciphertext: stored.ciphertext, kmsKeyName: stored.kms_key_name };
}

/** Write a refreshed bundle, only if the stored ciphertext is still the one refreshed from. True when written. */
async function writeRefreshedCredential(
  sql: SQL,
  args: {
    credentialId: string;
    expectedCiphertext: string;
    ciphertext: string;
    keyName: string;
    fingerprint: string;
    metadata: Record<string, string>;
  },
): Promise<boolean> {
  const [written] = await patiently(sql, (tx) => tx`
    UPDATE organization_credentials
    SET ciphertext = ${args.ciphertext}, kms_key_name = ${args.keyName},
        value_fingerprint = ${args.fingerprint},
        updated_at = ${new Date().toISOString()}::timestamptz,
        safe_metadata = safe_metadata || ${JSON.stringify(args.metadata)}::jsonb
    WHERE id = ${args.credentialId} AND deleted_at IS NULL AND ciphertext = ${args.expectedCiphertext}
    RETURNING id
  `);
  return Boolean(written);
}

/**
 * The subscription a user's next retry of `model` is served on, within a Link
 * grant if any. Null when no subscription can serve, or when the grant is
 * unknown, revoked, another user's, or its user has left its organization.
 */
export async function nextUserSubscription(
  sql: SQL,
  args: { userId: string; provider: SubscriptionOAuthProvider; model: string; linkGrantId?: string },
): Promise<SubscriptionRow | null> {
  let granted: Set<string> | null = null;
  if (args.linkGrantId !== undefined) {
    const grant = await selectMemberLinkGrant(sql, args.linkGrantId, args.userId);
    if (grant === null) return null;
    granted = grantCredentialIds(grant.credentialIds);
  }
  let rows = await liveUserSubscriptions(sql, args.userId, args.provider);
  if (granted !== null) rows = rows.filter((candidate) => granted.has(candidate.id));
  // A model retry skips plans holding it without moving the active plan.
  return activeUserSubscription(rows, args.model);
}

/** Stamp a use at most every five minutes, so parallel requests do not serialize on the row. */
export async function touchLastUsed(sql: SQL, row: SubscriptionRow): Promise<void> {
  const now = nowUs();
  if (row.lastUsedAt !== null && row.lastUsedAt >= now - LAST_USED_INTERVAL_US) return;
  await stampLastUsed(sql, row.id, new Date(now / 1000));
  row.lastUsedAt = now;
}

// ---------------------------------------------------------------------------
// Operations (rules and intents in order)
// ---------------------------------------------------------------------------

/** Persist the subscription routing uses now as the active one. */
export async function activateUserSubscription(sql: SQL, rows: SubscriptionRow[]): Promise<SubscriptionRow | null> {
  const selected = activeUserSubscription(rows);
  if (selected !== null && needsActivation(rows, selected)) {
    const now = new Date();
    await setSubscriptionActivated(sql, selected.id, now);
    selected.activatedAt = now.getTime() * 1000;
  }
  return selected;
}

/**
 * Extend one subscription's hold to `until`; a hold only ever grows, so a
 * later or concurrent report with an earlier reset never shortens a longer one.
 */
export async function extendHold(sql: SQL, row: SubscriptionRow, until: Date, reason: string | null): Promise<void> {
  const stored = await growUnavailableHold(sql, row.id, until, reason);
  if (stored) row.unavailableUntil = stored.unavailableUntil;
}

/** Lift a subscription's hold: its provider serves it again. */
export async function readmit(sql: SQL, row: SubscriptionRow): Promise<void> {
  await clearUnavailableHold(sql, row.id);
  row.unavailableUntil = null;
}

/**
 * Hold one exhausted subscription until its reset and activate the next
 * (`mark_user_oauth_unavailable`). Without `credentialId` the newest hold is
 * extended, or else the active subscription is held. With `model`, only that
 * model is held and the plan keeps serving the rest.
 */
export async function markUserSubscriptionUnavailable(
  sql: SQL,
  args: {
    userId: string;
    provider: SubscriptionOAuthProvider;
    until: Date;
    reason: string;
    credentialId?: string;
    model?: string;
  },
): Promise<SubscriptionHoldResult> {
  const rows = await liveUserSubscriptions(sql, args.userId, args.provider);
  const row = holdTarget(rows, args.credentialId);
  if (row === null) return { updated: false, nextAvailable: false, credentialId: null };
  if (args.model !== undefined) {
    await holdModel(sql, row.id, args.model, args.until, args.reason);
    return { updated: true, nextAvailable: true, credentialId: row.id };
  }
  await extendHold(sql, row, args.until, args.reason);
  // Re-read: a concurrent hold may have landed on another plan meanwhile.
  const next = await activateUserSubscription(sql, await liveUserSubscriptions(sql, args.userId, args.provider));
  return { updated: true, nextAvailable: next !== null, credentialId: row.id };
}

/**
 * The user's plan of this provider that serves now: within `credentialIds`
 * when given, skipping plans holding `model`. With `moveActive`, the plan is
 * also persisted as the active one. Null when the user has no such plan.
 */
export async function userPlanToServe(
  sql: SQL,
  args: {
    userId: string;
    provider: SubscriptionOAuthProvider;
    credentialIds: Set<string> | null;
    model?: string;
    moveActive: boolean;
  },
): Promise<{ row: SubscriptionRow | null; resetsAt: number | null }> {
  let rows = await liveUserSubscriptions(sql, args.userId, args.provider);
  const credentialIds = args.credentialIds;
  if (credentialIds !== null) rows = rows.filter((record) => credentialIds.has(record.id));
  const row = args.moveActive ? await activateUserSubscription(sql, rows) : activeUserSubscription(rows, args.model);
  const holds = row === null ? rows.map((plan) => Math.max(activeUnavailableUntil(plan) ?? 0,
    args.model ? activeModelHolds(plan).get(args.model) ?? 0 : 0)) : [];
  return { row, resetsAt: holds.length && holds.every(Boolean) ? Math.min(...holds) / 1000 : null };
}

/** Whether any of a Link grant's subscriptions for the provider can serve now. */
export async function linkGrantHasAvailableSubscription(
  sql: SQL,
  grantId: string,
  provider: SubscriptionOAuthProvider,
): Promise<boolean> {
  const grant = await selectActiveLinkGrant(sql, grantId);
  if (!grant) return false;
  const granted = grantCredentialIds(grant.credentialIds);
  const now = nowUs();
  return grantHasAvailable(await liveUserSubscriptions(sql, grant.userId, provider), granted, now);
}

/**
 * Store how much of its quota a subscription last reported used
 * (`record_user_oauth_usage`).
 */
export async function recordUserSubscriptionUsage(
  sql: SQL,
  args: { userId: string; credentialId: string; usage: Usage },
): Promise<boolean> {
  return await recordUsageMetadata(sql, args);
}

/**
 * A fresh access token and provider account id for one subscription
 * (`subscription_access`). A token expiring within five minutes is refreshed
 * and the new bundle re-encrypted and stored at once: the provider may
 * already have invalidated the old rotating refresh token.
 *
 * Python holds the row lock across the provider call. Here no pooled
 * connection is held during any outbound call (the pool is small and a
 * provider can take seconds): the row is read, released, refreshed, and
 * written back only if its ciphertext is still the one refreshed from, a
 * compare-and-swap that stands in for the lock. A refresh that loses (or
 * fails because another process, such as the control plane, already rotated
 * the token) serves the stored token when that one is fresh.
 */
export async function subscriptionAccess(
  db: RoutingDb,
  row: SubscriptionRow,
  deps: SubscriptionAccessDeps,
): Promise<SubscriptionAccess> {
  const credential = storedCredential(row.oauthProvider, await deps.cipher.decrypt(row.ciphertext, row.kmsKeyName));
  if (isFresh(credential, nowUs())) {
    return { credentialId: row.id, accessToken: credential.accessToken, accountId: credential.accountId };
  }
  const pending = refreshes.get(row.id);
  if (pending !== undefined) return await pending;
  const refresh = refreshStored(db, row, deps).finally(() => refreshes.delete(row.id));
  refreshes.set(row.id, refresh);
  return await refresh;
}

async function readStored(db: RoutingDb, id: string): Promise<StoredCiphertext> {
  const stored = await db.run((sql) => selectStoredCiphertext(sql, id));
  if (!stored) throw new Error("Connected subscription credential is unavailable for this user.");
  return stored;
}

async function freshStored(
  db: RoutingDb,
  row: SubscriptionRow,
  deps: SubscriptionAccessDeps,
): Promise<{ stored: StoredCiphertext; credential: StoredCredential; fresh: boolean }> {
  const stored = await readStored(db, row.id);
  const credential = storedCredential(
    stored.oauthProvider,
    await deps.cipher.decrypt(stored.ciphertext, stored.kmsKeyName),
  );
  return { stored, credential, fresh: isFresh(credential, nowUs()) };
}

const REFRESHED_WRITE_ATTEMPTS = 3;

async function refreshStored(db: RoutingDb, row: SubscriptionRow, deps: SubscriptionAccessDeps): Promise<SubscriptionAccess> {
  const served = (credential: StoredCredential): SubscriptionAccess => ({
    credentialId: row.id,
    accessToken: credential.accessToken,
    accountId: credential.accountId,
  });
  // Another refresh may have stored a fresh token since `row` was read.
  const current = await freshStored(db, row, deps);
  if (current.fresh) return served(current.credential);
  let tokens: OAuthTokens;
  try {
    tokens = await refreshOAuth(current.credential, { fetch: deps.fetch });
  } catch (error) {
    // Another process may have rotated the refresh token first.
    const after = await freshStored(db, row, deps);
    if (after.fresh) return served(after.credential);
    throw error;
  }
  if (tokens.provider !== current.credential.provider) {
    throw new Error("Subscription OAuth provider returned a mismatched credential.");
  }
  const { ciphertext, keyName } = await deps.cipher.encrypt(serializeCredential(tokens));
  const write = {
    credentialId: row.id,
    expectedCiphertext: current.stored.ciphertext,
    ciphertext,
    keyName,
    fingerprint: createHash("sha256").update(tokens.accessToken, "utf8").digest("hex"),
    metadata: tokenMetadata(tokens),
  };
  // The provider has already rotated the refresh token, so a failed write is
  // retried rather than dropping the only valid copy.
  let written = false;
  for (let attempt = 1; ; attempt += 1) {
    try {
      written = await db.run((sql) => writeRefreshedCredential(sql, write));
      break;
    } catch (error) {
      if (attempt >= REFRESHED_WRITE_ATTEMPTS) throw error;
    }
  }
  if (!written) {
    // Another refresh stored its token first; serve that one.
    const after = await freshStored(db, row, deps);
    if (after.fresh) return served(after.credential);
    throw new Error("Subscription token refresh lost to a concurrent update.");
  }
  row.ciphertext = ciphertext;
  row.kmsKeyName = keyName;
  // Display metadata waits until the rotated refresh token is stored.
  const plan = await refreshedClaudePlan(tokens, deps.fetch);
  if (plan !== undefined) {
    await db.run((sql) => sql`
      UPDATE organization_credentials
      SET safe_metadata = safe_metadata || ${JSON.stringify({ plan })}::jsonb
      WHERE id = ${row.id} AND ciphertext = ${ciphertext}
    `).catch(() => console.warn("Anthropic subscription plan not stored."));
  }
  return { credentialId: row.id, accessToken: tokens.accessToken, accountId: tokens.accountId };
}

/**
 * Claude Code's plan, from the profile endpoint, after a refresh. Display only:
 * a failure there leaves the plan as it was.
 */
async function refreshedClaudePlan(tokens: OAuthTokens, fetch: OAuthFetch): Promise<string | undefined> {
  if (tokens.provider !== "anthropic_claude_code") return undefined;
  try {
    const response = await fetch(CLAUDE_PROFILE_URL, {
      method: "GET",
      headers: {
        Accept: "application/json",
        Authorization: `Bearer ${tokens.accessToken}`,
        "anthropic-beta": "oauth-2025-04-20",
      },
      signal: AbortSignal.timeout(30_000),
    });
    if (!response.ok) throw new Error(`status ${response.status}`);
    return claudePlan(await response.json());
  } catch {
    console.warn("Anthropic subscription profile unavailable; plan not updated.");
    return undefined;
  }
}
