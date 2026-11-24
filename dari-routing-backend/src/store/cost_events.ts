import type { RoutingDb } from "../db/client";
import { newId } from "../db/ids";
import { parseUsageCostReport } from "./routing_report";

const ROUTING_REQUESTED_MODEL = "dari/routing";

/**
 * Port of `RoutingUsageRecorder.record_llm_call`: one managed `llm_call` cost
 * event per routed call billed to a Dari-managed provider key, returning its
 * ID. A provider request ID the organization was already billed for returns
 * the existing event, so a retried report does not bill twice. The check is
 * best-effort, as in the control plane: there is deliberately no unique index
 * on the key (sandbox events reuse one provider request ID across intervals),
 * so two truly concurrent reports can both land.
 */
export async function recordRoutingUsage(db: RoutingDb, payload: unknown): Promise<string> {
  const usage = parseUsageCostReport(payload);
  return await db.run(async (sql) => {
    const [existing] = (await sql`
      SELECT id FROM cost_events
      WHERE organization_id = ${usage.organizationId}
        AND event_kind = 'llm_call'
        AND provider_request_id = ${usage.providerRequestId}
      LIMIT 1
    `) as Array<{ id: string }>;
    if (existing !== undefined) return existing.id;
    const id = newId("cost");
    await sql`INSERT INTO cost_events ${sql({
      id,
      organization_id: usage.organizationId,
      event_kind: "llm_call",
      provider: usage.provider,
      managed: true,
      provider_request_id: usage.providerRequestId,
      model: usage.model,
      input_tokens: usage.inputTokens,
      cached_input_tokens: usage.cachedInputTokens,
      reasoning_tokens: 0,
      output_tokens: usage.outputTokens,
      input_cost_usd: usage.inputCostUsd,
      cached_input_cost_usd: usage.cachedInputCostUsd,
      reasoning_cost_usd: "0",
      output_cost_usd: usage.outputCostUsd,
      total_cost_usd: usage.totalCostUsd,
      started_at: usage.startedAt,
      ended_at: usage.endedAt,
      metadata_json: JSON.stringify({
        source: "routing_api",
        router_id: usage.routerId,
        requested_model: ROUTING_REQUESTED_MODEL,
        selected_model: usage.model,
        usage_estimated: usage.usageEstimated,
      }),
    })}`;
    return id;
  });
}
