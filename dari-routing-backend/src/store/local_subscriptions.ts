import type { RoutingDb } from "../db/client";
import { newId } from "../db/ids";

/** One plan as a connected gateway reports it: metadata only, never a token. */
export type LocalSubscriptionReport = {
  localId: string;
  provider: string;
  label: string | null;
  accountEmail: string | null;
  accountId: string | null;
  plan: string | null;
  connectedAt: string;
  lastUsedAt: string | null;
  unavailableUntil: string | null;
  unavailableReason: string | null;
  modelHolds: Record<string, { until: string; reason: string }>;
  usage: Record<string, string>;
};

export type LocalSubscriptionSnapshot = {
  organizationId: string;
  userId: string;
  gatewayId: string;
  gatewayName: string;
  subscriptions: LocalSubscriptionReport[];
};

/**
 * Replaces the user's snapshot from one gateway: reported plans are upserted
 * by (gateway, local ID), the gateway's others are deleted. Returns each
 * reported plan's row ID, or null when the gateway ID is another user's. A
 * gateway whose user switched organizations moves its plans to the new one.
 */
export async function replaceLocalSubscriptions(
  db: RoutingDb,
  snapshot: LocalSubscriptionSnapshot,
): Promise<Array<{ local_id: string; id: string }> | null> {
  return await db.run((sql) =>
    sql.begin(async (tx) => {
      // Serializes concurrent syncs from one gateway.
      await tx`SELECT pg_advisory_xact_lock(hashtextextended(${`local_subscriptions:${snapshot.gatewayId}`}, 0))`;
      const [foreign] = await tx`
        SELECT 1 AS present FROM local_subscriptions
        WHERE gateway_id = ${snapshot.gatewayId}
          AND owner_user_id <> ${snapshot.userId}
        LIMIT 1
      `;
      if (foreign) return null;
      const localIds = snapshot.subscriptions.map((subscription) => subscription.localId);
      await tx`
        DELETE FROM local_subscriptions
        WHERE gateway_id = ${snapshot.gatewayId} AND NOT (local_id = ANY(${tx.array(localIds, "TEXT")}))
      `;
      const stored: Array<{ local_id: string; id: string }> = [];
      for (const subscription of snapshot.subscriptions) {
        const [row] = (await tx`
          INSERT INTO local_subscriptions ${tx({
            id: newId("lsub"),
            organization_id: snapshot.organizationId,
            owner_user_id: snapshot.userId,
            gateway_id: snapshot.gatewayId,
            gateway_name: snapshot.gatewayName,
            local_id: subscription.localId,
            provider: subscription.provider,
            label: subscription.label,
            account_email: subscription.accountEmail,
            account_id: subscription.accountId,
            plan: subscription.plan,
            connected_at: subscription.connectedAt,
            last_used_at: subscription.lastUsedAt,
            unavailable_until: subscription.unavailableUntil,
            unavailable_reason: subscription.unavailableReason,
            model_holds: JSON.stringify(subscription.modelHolds),
            usage: JSON.stringify(subscription.usage),
          })}
          ON CONFLICT (gateway_id, local_id) DO UPDATE SET
            organization_id = EXCLUDED.organization_id,
            gateway_name = EXCLUDED.gateway_name,
            provider = EXCLUDED.provider,
            label = EXCLUDED.label,
            account_email = EXCLUDED.account_email,
            account_id = EXCLUDED.account_id,
            plan = EXCLUDED.plan,
            connected_at = EXCLUDED.connected_at,
            last_used_at = EXCLUDED.last_used_at,
            unavailable_until = EXCLUDED.unavailable_until,
            unavailable_reason = EXCLUDED.unavailable_reason,
            model_holds = EXCLUDED.model_holds,
            usage = EXCLUDED.usage,
            updated_at = now()
          RETURNING id, local_id
        `) as Array<{ id: string; local_id: string }>;
        stored.push({ local_id: row!.local_id, id: row!.id });
      }
      return stored;
    }),
  );
}

/**
 * The plans the user's other computers report to hosted Dari (never this
 * gateway's own, which the gateway checks itself), for the same-account check.
 */
export async function reportedOtherComputerAccounts(
  db: RoutingDb,
  userId: string,
  gatewayId: string,
): Promise<Array<{ provider: string; accountId: string | null; accountEmail: string | null; gatewayName: string }>> {
  const rows = await db.run((sql) => sql`
    SELECT provider, account_id, account_email, gateway_name
    FROM local_subscriptions
    WHERE owner_user_id = ${userId} AND gateway_id <> ${gatewayId}
      AND updated_at > now() - interval '1 day'
    ORDER BY connected_at ASC, id ASC
  `) as Array<{ provider: string; account_id: string | null; account_email: string | null; gateway_name: string }>;
  return rows.map((row) => ({
    provider: row.provider,
    accountId: row.account_id,
    accountEmail: row.account_email,
    gatewayName: row.gateway_name,
  }));
}
