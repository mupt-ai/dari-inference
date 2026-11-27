import type { SubscriptionOAuthProvider } from "@mupt-ai/dari-gateway/providers/subscription_limits";
import type { SubscriptionUsageReport } from "@mupt-ai/dari-gateway/platform/platform";

import { credentialCipher } from "../credentials/cipher";
import type { RoutingDb } from "../db/client";
import { reconcileClaude, reconcileCodex, type ResetPolicy } from "../store/subscription_recovery";
import {
  linkGrantHasAvailableSubscription,
  markUserSubscriptionUnavailable,
  nextUserSubscription,
  recordUserSubscriptionUsage,
  subscriptionAccess,
  subscriptionAccount,
  touchLastUsed,
  type SubscriptionAccessDeps,
} from "../store/subscriptions";

export type SubscriptionHoldRequest = {
  userId: string;
  provider: SubscriptionOAuthProvider;
  until: Date;
  reason: string;
  credentialId?: string;
  model?: string;
  linkGrantId?: string;
  resetPolicy: ResetPolicy;
};

/** The hosted platform's personal-subscription writes, straight against Postgres. */
export type HostedSubscriptions = {
  /** Hold an exhausted subscription (or one model on it); whether another plan now serves. */
  markUnavailable(hold: SubscriptionHoldRequest): Promise<boolean>;
  /** The plan that serves a retry of this model, within the Link grant if any. */
  next(request: {
    userId: string;
    provider: SubscriptionOAuthProvider;
    model: string;
    linkGrantId?: string;
  }): Promise<{ credentialId: string; apiKey: string; account?: string } | undefined>;
  recordUsage(report: SubscriptionUsageReport): Promise<void>;
};

/**
 * Subscription holds, retries, and usage reports, against Postgres. The cipher is built on first use so an unconfigured KMS key
 * fails the request that needs it.
 */
export function hostedSubscriptions(
  db: () => RoutingDb,
  options: { cipher?: () => SubscriptionAccessDeps["cipher"]; fetch?: SubscriptionAccessDeps["fetch"] } = {},
): HostedSubscriptions {
  let deps: SubscriptionAccessDeps | undefined;
  const accessDeps = (): SubscriptionAccessDeps => {
    deps ??= {
      cipher: (options.cipher ?? credentialCipher)(),
      fetch: options.fetch ?? ((url, init) => fetch(url, init)),
    };
    return deps;
  };

  return {
    async markUnavailable(hold) {
      // Provider calls run between short connection uses, never inside one.
      const result = await db().run((sql) => markUserSubscriptionUnavailable(sql, hold));
      let nextAvailable = result.nextAvailable;
      if (hold.model === undefined && result.credentialId !== null) {
        if (hold.provider === "openai_codex") {
          // Codex reports the real reset windows and can spend a banked reset.
          nextAvailable = await reconcileCodex(db(), accessDeps(), hold.userId, result.credentialId, hold.resetPolicy);
        } else if (hold.provider === "anthropic_claude_code" && !nextAvailable) {
          // Claude Code can spend a banked limit reset once the whole pool is held.
          nextAvailable = await reconcileClaude(db(), accessDeps(), hold.userId, hold.resetPolicy);
        }
      }
      if (hold.model === undefined && hold.linkGrantId !== undefined) {
        // A Link grant may only fail over among the plans the user granted.
        const grantId = hold.linkGrantId;
        nextAvailable = await db().run((sql) => linkGrantHasAvailableSubscription(sql, grantId, hold.provider));
      }
      return nextAvailable;
    },

    async next(request) {
      const row = await db().run((sql) => nextUserSubscription(sql, request));
      if (row === null) return undefined;
      const access = await subscriptionAccess(db(), row, accessDeps());
      await db().run((sql) => touchLastUsed(sql, row));
      const account = subscriptionAccount(row);
      return { credentialId: row.id, apiKey: access.accessToken, ...(account === null ? {} : { account }) };
    },

    async recordUsage(report) {
      await db().run(async (sql) => {
        await recordUserSubscriptionUsage(sql, {
          userId: report.userId,
          credentialId: report.credentialId,
          usage: {
            utilization: report.usage.utilization,
            resetsAt: report.usage.resetsAt.getTime() * 1000,
            windows: report.usage.windows.map((window) => ({
              modelFamily: window.modelFamily ?? null,
              minutes: window.minutes,
              utilization: window.utilization,
              resetsAt: window.resetsAt.getTime() * 1000,
            })),
          },
        });
      });
    },
  };
}
