import {
  claimClaudeReset as claimProviderClaudeReset,
  claudeOrganizationUuid,
  claudeUsageReport,
  codexResets,
  codexUsage,
  consumeCodexReset,
  nextClaudeGrant,
  uuidv5,
  type CodexUsage,
} from "@mupt-ai/dari-gateway/providers/subscription_resets";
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

type Outcome = "skipped" | "spent" | "restored";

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
    creditIds = (await codexResets(deps.fetch, access)).map((credit) => credit.id);
  } catch (error) {
    console.error("codex reset credit read failed", error);
    return "skipped";
  }
  if (creditIds.length === 0) return "skipped";
  let outcome: string;
  try {
    // One outage is one exhausted window, so its reset names it.
    outcome = await consumeCodexReset(deps.fetch, access, creditIds[0]!, uuidv5(`${row.id}:${Math.trunc(recovery / 1e6)}`, CODEX_REDEEM_NAMESPACE));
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
    result = await claimProviderClaudeReset(deps.fetch, token, {
      ...grant,
      // One outage is one held window, so its end names it.
      requestId: uuidv5(`${row.id}:${Math.trunc(until / 1e6)}`, CLAUDE_CLAIM_NAMESPACE),
    });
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
  const grantId = nextClaudeGrant(await claudeUsageReport(fetch, token));
  if (grantId === null) return null;
  const organizationUuid = await claudeOrganizationUuid(fetch, token);
  return organizationUuid === null ? null : { organizationUuid, grantId };
}
