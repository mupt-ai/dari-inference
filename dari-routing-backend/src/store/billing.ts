import type { SQL } from "bun";

// PRO_BILLING_SUBSCRIPTION_STATUSES in the control plane.
const PRO_STATUSES = ["active", "trialing", "past_due", "unpaid"];

/**
 * Whether managed spend has used up the organization's live credit grants
 * (`is_organization_credit_exhausted`). The sums stay `numeric` in SQL so
 * no dollar amount passes through a float.
 */
export async function creditExhausted(sql: SQL, organizationId: string): Promise<boolean> {
  // The cost sum's bare `managed` matches the partial index
  // ix_cost_events_organization_id_managed_cost verbatim; `managed IS true`
  // would not use it.
  const [row] = (await sql`
    SELECT
      (SELECT coalesce(sum(amount_usd), 0) FROM organization_credit_grants
        WHERE organization_id = ${organizationId}
          AND deleted_at IS NULL
          AND (expires_at IS NULL OR expires_at > now()))
      - (SELECT coalesce(sum(total_cost_usd), 0) FROM cost_events
        WHERE organization_id = ${organizationId} AND managed)
      <= 0 AS exhausted
  `) as Array<{ exhausted: boolean }>;
  return row!.exhausted;
}

/** Autorouting rides on the paid plan, paid or complimentary (`autorouting_allowed`). */
export async function autoroutingAllowed(sql: SQL, organizationId: string): Promise<boolean> {
  const [row] = (await sql`
    SELECT EXISTS (
      SELECT 1 FROM organizations o
      JOIN organization_billing_subscriptions s ON s.organization_id = o.id
      WHERE o.id = ${organizationId}
        AND o.deleted_at IS NULL
        AND s.provider = 'stripe'
        AND s.status IN ${sql(PRO_STATUSES)}
        AND s.deleted_at IS NULL
    ) AS allowed
  `) as Array<{ allowed: boolean }>;
  return row!.allowed;
}
