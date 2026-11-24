import type { SQL } from "bun";

import { authenticateApiKey } from "../auth/api_keys";
import type { RoutingDb } from "../db/client";

export type RequestCost = {
  request_id: string;
  model_cost_usd: string | null;
  selected_model: string | null;
  provider_key_source: string | null;
};

export type RequestCosts = { data: RequestCost[]; complete: boolean };

type CostRow = {
  request_id: string;
  status: string;
  billing_provider_attempts: unknown;
  provider_pricing_known: boolean | null;
  provider_total_cost_usd: string | null;
  selected_model: string | null;
  provider_key_source: string | null;
};

/**
 * Port of `request_costs`: what each of a key's own requests cost, without
 * content. Null when the key is not accepted. Only the requested IDs and
 * their pricing fields are read, never blobs or other conversation rows.
 */
export async function requestCosts(db: RoutingDb, apiKey: string, requestIds: string[]): Promise<RequestCosts | null> {
  return await db.run(async (sql) => {
    const auth = await authenticateApiKey(sql, apiKey, { requiredKeyType: null, touchLastUsed: false });
    if (auth === null) return null;
    const rows = (await sql`
      SELECT request_id, status, billing_provider_attempts, provider_pricing_known,
        provider_total_cost_usd, selected_model, provider_key_source
      FROM routing_requests
      WHERE organization_id = ${auth.organizationId}
        AND api_key_id = ${auth.apiKeyId}
        AND request_id IN ${sql(requestIds)}
    `) as CostRow[];
    const data = rows.map((row) => ({
      request_id: row.request_id,
      model_cost_usd: modelCost(row),
      selected_model: row.selected_model,
      provider_key_source: row.provider_key_source,
    }));
    return { data, complete: data.length === requestIds.length };
  });
}

type PricedAttempt = {
  outcome: unknown;
  provider_input_tokens?: unknown;
  provider_cache_read_tokens?: unknown;
  provider_cache_write_tokens?: unknown;
  provider_output_tokens?: unknown;
  provider_cost_usd?: unknown;
  provider_pricing_known?: unknown;
  usage_estimated?: unknown;
};

/**
 * `model_cost`: the sum of known, non-estimated costs of the attempts that
 * consumed tokens, as an exact decimal string; null while any is unknown.
 */
function modelCost(row: CostRow): string | null {
  if (row.status !== "completed" && row.status !== "provider_error" && row.status !== "aborted") return null;
  const attempts = row.billing_provider_attempts;
  let total: Decimal | null;
  if (Array.isArray(attempts) && attempts.length > 0) {
    if (!attempts.every(isPricedAttempt)) return null;
    // A failed attempt with explicit zero token usage contributes no cost.
    const billable = attempts.filter((attempt) => !hasNoUsage(attempt));
    if (billable.some((attempt) => attempt.provider_pricing_known !== true || attempt.usage_estimated === true || attempt.provider_cost_usd == null)) {
      return null;
    }
    total = billable.reduce((sum, attempt) => addDecimals(sum, parseDecimal(attempt.provider_cost_usd as string)!), ZERO);
  } else if (row.status === "completed" && row.provider_pricing_known === true) {
    // Older terminal records predate attempt-level billing facts.
    total = row.provider_total_cost_usd === null ? null : parseDecimal(row.provider_total_cost_usd);
  } else {
    return null;
  }
  if (total === null || total.negative) return null;
  return formatDecimal(total);
}

function isPricedAttempt(value: unknown): value is PricedAttempt {
  if (typeof value !== "object" || value === null) return false;
  const attempt = value as PricedAttempt;
  const tokenOk = (count: unknown) => count == null || (Number.isInteger(count) && (count as number) >= 0);
  return (
    typeof attempt.outcome === "string"
    && tokenOk(attempt.provider_input_tokens)
    && tokenOk(attempt.provider_cache_read_tokens)
    && tokenOk(attempt.provider_cache_write_tokens)
    && tokenOk(attempt.provider_output_tokens)
    && (attempt.provider_cost_usd == null || (typeof attempt.provider_cost_usd === "string" && parseDecimal(attempt.provider_cost_usd) !== null))
    && typeof attempt.provider_pricing_known === "boolean"
    && (attempt.usage_estimated === undefined || typeof attempt.usage_estimated === "boolean")
  );
}

function hasNoUsage(attempt: PricedAttempt): boolean {
  return (
    attempt.outcome === "provider_failed"
    && !attempt.provider_input_tokens
    && !attempt.provider_cache_read_tokens
    && !attempt.provider_cache_write_tokens
    && !attempt.provider_output_tokens
    && attempt.provider_cost_usd == null
  );
}

// Exact decimal arithmetic, as Python's Decimal adds and `format(d, "f")`
// prints: the sum keeps the finest exponent of its terms.
type Decimal = { coefficient: bigint; exponent: number; negative: boolean };
const ZERO: Decimal = { coefficient: 0n, exponent: 0, negative: false };

function parseDecimal(text: string): Decimal | null {
  const match = /^([+-]?)(\d*)(?:\.(\d*))?(?:[eE]([+-]?\d+))?$/.exec(text.trim());
  if (!match || (match[2] === "" && (match[3] ?? "") === "")) return null;
  const fraction = match[3] ?? "";
  return {
    coefficient: BigInt(`${match[2]}${fraction}` || "0"),
    exponent: Number(match[4] ?? 0) - fraction.length,
    negative: match[1] === "-" && BigInt(`${match[2]}${fraction}` || "0") !== 0n,
  };
}

function addDecimals(a: Decimal, b: Decimal): Decimal {
  const exponent = Math.min(a.exponent, b.exponent);
  const scaled = (d: Decimal) => (d.negative ? -1n : 1n) * d.coefficient * 10n ** BigInt(d.exponent - exponent);
  const sum = scaled(a) + scaled(b);
  return { coefficient: sum < 0n ? -sum : sum, exponent, negative: sum < 0n };
}

function formatDecimal(d: Decimal): string {
  const sign = d.negative ? "-" : "";
  if (d.exponent >= 0) return `${sign}${d.coefficient * 10n ** BigInt(d.exponent)}`;
  const digits = d.coefficient.toString().padStart(-d.exponent + 1, "0");
  return `${sign}${digits.slice(0, d.exponent)}.${digits.slice(d.exponent)}`;
}
