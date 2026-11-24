import { createHash } from "node:crypto";
import { isRecord } from "@mupt-ai/dari-router/policy-engine";
import type { OAuthFetch } from "@mupt-ai/dari-gateway/self_host/subscriptions/oauth";

import {
  activateUserSubscription,
  activeUserSubscription,
  extendHold,
  liveUserSubscriptions,
  nowUs,
  readmit,
  subscriptionAccess,
  type SubscriptionAccessDeps,
  type SubscriptionRow,
} from "./subscriptions";
import type { RoutingDb } from "../db/client";

/**
 * After a usage-limit hold lands, ask the provider when the plan really
 * returns and, once every plan of the user is held, recover the pool: the
 * control plane's `codex_recovery.py` and `claude_recovery.py`. No pooled
 * connection is held during a provider call; each write is idempotent
 * (holds only grow, a readmit clears).
 */

// A window this full is the one blocking the plan.
const EXHAUSTED_PERCENT = 99;
// Redeeming or claiming twice for one outage must reuse the same request id.
const CODEX_REDEEM_NAMESPACE = "5f0b3d1e-6a43-4f0e-9a4f-1c2d0b8e7a11";
const CLAUDE_CLAIM_NAMESPACE = "9b6e2f4a-3c1d-4e8b-a7f0-2d5c8e1b6a93";
const CODEX_BACKEND_URL = "https://chatgpt.com/backend-api";
const CLAUDE_BASE_URL = "https://api.anthropic.com";
// Anthropic offers grants only to the Claude Code CLI surface.
const CLAUDE_USER_AGENT = "claude-cli/2.1.280 (external, cli)";
const CLAUDE_PROGRAM = "cedar_ember";

type Outcome = "skipped" | "spent" | "restored";

type CodexUsage = {
  allowed: boolean | null;
  limitReached: boolean | null;
  // [used_percent, reset_at unix seconds] for the primary and weekly windows.
  windows: Array<[number, number | null]>;
  availableResets: number;
};

/**
 * Correct a held ChatGPT subscription's return time from Codex's usage
 * report (holds only grow), and when every ChatGPT subscription is held,
 * readmit one Codex already allows or redeem one banked reset on the plan
 * that would stay out longest, among those whose owner turned it on.
 * Returns whether a ChatGPT subscription now serves this user.
 */
export async function reconcileCodex(
  db: RoutingDb,
  deps: SubscriptionAccessDeps,
  userId: string,
  heldCredentialId: string,
): Promise<boolean> {
  const rows = await db.run((sql) => liveUserSubscriptions(sql, userId, "openai_codex"));
  const usages = new Map<string, CodexUsage | null>();
  const held = rows.find((row) => row.id === heldCredentialId);
  if (held !== undefined) {
    const usage = await codexUsageOf(db, deps, held);
    usages.set(held.id, usage);
    const recovery = usage === null ? null : naturalRecovery(usage, nowUs());
    if (recovery !== null && recovery > (held.unavailableUntil ?? -Infinity)) {
      await db.run((sql) => extendHold(sql, held, new Date(recovery / 1000), null));
    }
  }
  if (activeUserSubscription(rows) === null) await recoverCodexPool(db, deps, rows, usages, heldCredentialId);
  return await activateCurrent(db, userId, "openai_codex");
}

async function recoverCodexPool(
  db: RoutingDb,
  deps: SubscriptionAccessDeps,
  rows: SubscriptionRow[],
  usages: Map<string, CodexUsage | null>,
  heldCredentialId: string,
): Promise<void> {
  const now = nowUs();
  const candidates: Array<{ recovery: number; row: SubscriptionRow }> = [];
  for (const row of rows) {
    if (!usages.has(row.id)) usages.set(row.id, await codexUsageOf(db, deps, row));
    const usage = usages.get(row.id);
    if (!usage) continue;
    // The just-exhausted plan's report can lag its own 429.
    if (usage.allowed === true && row.id !== heldCredentialId) {
      await db.run((sql) => readmit(sql, row));
      return;
    }
    const recovery = naturalRecovery(usage, now);
    if (row.autoRedeemResets && recovery !== null && usage.availableResets > 0) candidates.push({ recovery, row });
  }
  // The subscription that would stay out longest gains the most from a reset.
  candidates.sort((a, b) => b.recovery - a.recovery || (a.row.id < b.row.id ? 1 : a.row.id > b.row.id ? -1 : 0));
  for (const { recovery, row } of candidates) {
    const outcome = await redeemCodexReset(db, deps, row, recovery);
    if (outcome === "restored") await db.run((sql) => readmit(sql, row));
    // At most one credit per outage, even when Codex has not caught up.
    if (outcome !== "skipped") return;
  }
}

/** When a blocked plan returns on its own: the latest exhausted window's reset (µs). */
function naturalRecovery(usage: CodexUsage, now: number): number | null {
  if (usage.allowed !== false && usage.limitReached !== true) return null;
  const future = usage.windows
    .filter(([used, resetAt]) => used >= EXHAUSTED_PERCENT && resetAt !== null)
    .map(([, resetAt]) => resetAt! * 1e6)
    .filter((reset) => reset > now);
  return future.length > 0 ? Math.max(...future) : null;
}

async function redeemCodexReset(
  db: RoutingDb,
  deps: SubscriptionAccessDeps,
  row: SubscriptionRow,
  recovery: number,
): Promise<Outcome> {
  let access: { accessToken: string; accountId: string | null };
  let creditIds: string[];
  try {
    access = await subscriptionAccess(db, row, deps);
    creditIds = await codexResetCreditIds(deps.fetch, access.accessToken, access.accountId);
  } catch (error) {
    console.error("codex reset credit read failed", error);
    return "skipped";
  }
  if (creditIds.length === 0) return "skipped";
  let outcome: string;
  try {
    const body = await codexRequest(deps.fetch, "POST", "/wham/rate-limit-reset-credits/consume", access, {
      // One outage is one exhausted window, so its reset names it.
      redeem_request_id: uuidv5(`${row.id}:${Math.trunc(recovery / 1e6)}`, CODEX_REDEEM_NAMESPACE),
      credit_id: creditIds[0],
    });
    outcome = typeof body.code === "string" ? body.code : "unknown";
  } catch (error) {
    // The credit may have been spent; never risk a second one.
    console.error("codex reset redemption failed", error);
    return "spent";
  }
  // Codex just restored this plan; its usage report may still lag.
  if (outcome === "reset") return "restored";
  if (outcome === "no_credit" || outcome === "nothing_to_reset") {
    // Codex declined without spending a credit; try another subscription.
    console.info("codex reset redemption declined", outcome);
    return "skipped";
  }
  if (outcome !== "already_redeemed") {
    // An unrecognized answer may still have spent the credit.
    console.warn("codex reset redemption outcome unknown", outcome);
    return "spent";
  }
  // A repeat for this outage: readmit only once Codex confirms the plan serves.
  try {
    return (await codexUsage(deps.fetch, access)).allowed === true ? "restored" : "spent";
  } catch (error) {
    console.error("codex usage read failed", error);
    return "spent";
  }
}

async function codexUsageOf(db: RoutingDb, deps: SubscriptionAccessDeps, row: SubscriptionRow): Promise<CodexUsage | null> {
  try {
    return await codexUsage(deps.fetch, await subscriptionAccess(db, row, deps));
  } catch (error) {
    // The usage report only refines a hold that already landed.
    console.error("codex usage read failed", error);
    return null;
  }
}

async function codexUsage(fetch: OAuthFetch, access: { accessToken: string; accountId: string | null }): Promise<CodexUsage> {
  const body = await codexRequest(fetch, "GET", "/wham/usage", access);
  const rateLimit = isRecord(body.rate_limit) ? body.rate_limit : {};
  const windows: Array<[number, number | null]> = [];
  for (const name of ["primary_window", "secondary_window"]) {
    const window = rateLimit[name];
    if (!isRecord(window) || typeof window.used_percent !== "number") continue;
    windows.push([window.used_percent, Number.isInteger(window.reset_at) ? (window.reset_at as number) : null]);
  }
  const credits = body.rate_limit_reset_credits;
  const available = isRecord(credits) ? credits.available_count : 0;
  return {
    allowed: typeof rateLimit.allowed === "boolean" ? rateLimit.allowed : null,
    limitReached: typeof rateLimit.limit_reached === "boolean" ? rateLimit.limit_reached : null,
    windows,
    availableResets: Number.isInteger(available) ? Math.max(available as number, 0) : 0,
  };
}

async function codexResetCreditIds(fetch: OAuthFetch, accessToken: string, accountId: string | null): Promise<string[]> {
  const body = await codexRequest(fetch, "GET", "/wham/rate-limit-reset-credits", { accessToken, accountId });
  const credits = (Array.isArray(body.credits) ? body.credits : []).filter(
    (credit): credit is Record<string, unknown> & { id: string } =>
      isRecord(credit) && credit.reset_type === "codex_rate_limits" && credit.status === "available"
      && typeof credit.id === "string",
  );
  // Spend the credit that expires first.
  const expiry = (credit: Record<string, unknown>) => (typeof credit.expires_at === "string" && credit.expires_at ? credit.expires_at : "~");
  credits.sort((a, b) => (expiry(a) < expiry(b) ? -1 : expiry(a) > expiry(b) ? 1 : 0));
  return credits.map((credit) => credit.id);
}

async function codexRequest(
  fetch: OAuthFetch,
  method: string,
  path: string,
  access: { accessToken: string; accountId: string | null },
  payload?: Record<string, unknown>,
): Promise<Record<string, unknown>> {
  const headers: Record<string, string> = {
    Accept: "application/json",
    Authorization: `Bearer ${access.accessToken}`,
    "User-Agent": "Dari/1.0",
  };
  if (access.accountId) headers["ChatGPT-Account-Id"] = access.accountId;
  if (payload !== undefined) headers["Content-Type"] = "application/json";
  return await readJson(fetch, `${CODEX_BACKEND_URL}${path}`, {
    method,
    headers,
    ...(payload === undefined ? {} : { body: JSON.stringify(payload) }),
    signal: AbortSignal.timeout(8_000),
  }, "Codex usage request");
}

/**
 * When every Claude Code subscription of the user is held, claim one banked
 * limit reset on the plan that would stay out longest, among those whose
 * owner turned resets on. Returns whether a Claude Code subscription now serves.
 */
export async function reconcileClaude(db: RoutingDb, deps: SubscriptionAccessDeps, userId: string): Promise<boolean> {
  const rows = await db.run((sql) => liveUserSubscriptions(sql, userId, "anthropic_claude_code"));
  if (activeUserSubscription(rows) === null) {
    const now = nowUs();
    const candidates = rows
      .filter((row) => row.autoRedeemResets && (row.unavailableUntil ?? -Infinity) > now)
      .sort((a, b) => b.unavailableUntil! - a.unavailableUntil! || (a.id < b.id ? 1 : a.id > b.id ? -1 : 0));
    for (const row of candidates) {
      const outcome = await claimClaudeReset(db, deps, row, row.unavailableUntil!);
      if (outcome === "restored") await db.run((sql) => readmit(sql, row));
      // At most one reset per outage.
      if (outcome !== "skipped") break;
    }
  }
  return await activateCurrent(db, userId, "anthropic_claude_code");
}

// Re-read after the provider calls: other requests may have moved the pool meanwhile.
async function activateCurrent(db: RoutingDb, userId: string, provider: "openai_codex" | "anthropic_claude_code"): Promise<boolean> {
  return await db.run(async (sql) => (await activateUserSubscription(sql, await liveUserSubscriptions(sql, userId, provider))) !== null);
}

async function claimClaudeReset(db: RoutingDb, deps: SubscriptionAccessDeps, row: SubscriptionRow, until: number): Promise<Outcome> {
  let token: string;
  let grant: { organizationUuid: string; grantId: string } | null;
  try {
    token = (await subscriptionAccess(db, row, deps)).accessToken;
    grant = await usableClaudeGrant(deps.fetch, token);
  } catch (error) {
    console.error("claude reset grant read failed", error);
    return "skipped";
  }
  if (grant === null) return "skipped";
  let result: string;
  try {
    const body = await claudeRequest(
      deps.fetch,
      "POST",
      `/api/organizations/${grant.organizationUuid}/reset_rate_limits`,
      token,
      {
        program: CLAUDE_PROGRAM,
        grant_id: grant.grantId,
        // One outage is one held window, so its end names it.
        request_id: uuidv5(`${row.id}:${Math.trunc(until / 1e6)}`, CLAUDE_CLAIM_NAMESPACE),
      },
    );
    result = typeof body.result === "string" ? body.result : "unknown";
  } catch (error) {
    // The reset may have been spent; never risk a second one.
    console.error("claude reset claim failed", error);
    return "spent";
  }
  if (result === "reset") return "restored";
  if (result === "not_limited" || result === "ineligible" || result === "cooldown") {
    // Claude declined without spending a reset; try another subscription.
    console.info("claude reset claim declined", result);
    return "skipped";
  }
  // already_used, unavailable, or an unknown answer may have spent it.
  console.warn("claude reset claim not confirmed", result);
  return "spent";
}

async function usableClaudeGrant(fetch: OAuthFetch, token: string): Promise<{ organizationUuid: string; grantId: string } | null> {
  const usage = await claudeRequest(fetch, "GET", "/api/oauth/usage?cedar_ember=1&skip_spend=1", token);
  const status = usage.cedar_ember;
  if (!isRecord(status) || status.eligible !== true) return null;
  const grantId = status.next_grant_id;
  const grant = (Array.isArray(status.grants) ? status.grants : []).find(
    (candidate) => isRecord(candidate) && candidate.id === grantId,
  );
  if (typeof grantId !== "string" || !isRecord(grant) || grant.usable_now !== true) return null;
  const profile = await claudeRequest(fetch, "GET", "/api/oauth/profile", token);
  const organization = profile.organization;
  const organizationUuid = isRecord(organization) ? organization.uuid : undefined;
  if (typeof organizationUuid !== "string" || !organizationUuid) return null;
  return { organizationUuid, grantId };
}

async function claudeRequest(
  fetch: OAuthFetch,
  method: string,
  path: string,
  token: string,
  payload?: Record<string, unknown>,
): Promise<Record<string, unknown>> {
  const headers: Record<string, string> = {
    Accept: "application/json",
    Authorization: `Bearer ${token}`,
    "anthropic-beta": "oauth-2025-04-20",
    "User-Agent": CLAUDE_USER_AGENT,
  };
  if (payload !== undefined) headers["Content-Type"] = "application/json";
  return await readJson(fetch, `${CLAUDE_BASE_URL}${path}`, {
    method,
    headers,
    ...(payload === undefined ? {} : { body: JSON.stringify(payload) }),
    signal: AbortSignal.timeout(25_000),
  }, "Claude reset request");
}

async function readJson(fetch: OAuthFetch, url: string, init: RequestInit, operation: string): Promise<Record<string, unknown>> {
  const response = await fetch(url, init);
  if (!response.ok) {
    await response.body?.cancel();
    throw new Error(`${operation} failed with status ${response.status}.`);
  }
  const body: unknown = await response.json().catch(() => {
    throw new Error(`${operation} failed.`);
  });
  if (!isRecord(body)) throw new Error(`${operation} returned an invalid response.`);
  return body;
}

/** RFC 4122 name-based UUID (version 5), as Python's `uuid.uuid5`. */
export function uuidv5(name: string, namespace: string): string {
  const bytes = createHash("sha1")
    .update(Buffer.from(namespace.replaceAll("-", ""), "hex"))
    .update(name, "utf8")
    .digest()
    .subarray(0, 16);
  bytes[6] = (bytes[6]! & 0x0f) | 0x50;
  bytes[8] = (bytes[8]! & 0x3f) | 0x80;
  const hex = bytes.toString("hex");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}
