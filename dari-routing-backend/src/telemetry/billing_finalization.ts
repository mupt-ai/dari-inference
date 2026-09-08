import type { InteractionUsage } from "../interaction/types";
import { captureOperationalError } from "../observability/sentry";
import { enqueueRoutingBillingFinalizationTask } from "../platform/cloud_tasks";
import { internalBackendFetch } from "../platform/internal_backend";
import type { BillingAdmissionStamp, ProviderKeySource, ResolvedRouter } from "../types";
import { trackBackgroundTelemetry } from "./background";
import { finiteNumber, isRecord, tokenCount } from "./ingest_values";

const BILLING_EVENT_SCHEMA_VERSION = 1;

export type RoutingBillingTerminalOutcome =
  | "completed"
  | "customer_canceled"
  | "provider_failed"
  | "selection";

export type RoutingBillingProviderAttemptFacts = {
  provider: string;
  model: string;
  provider_key_source: ProviderKeySource;
  role: "primary" | "fallback";
  attempt: number;
  outcome: "completed" | "provider_failed" | "customer_canceled";
  provider_request_id: string | null;
  provider_input_tokens: number | null;
  provider_cache_read_tokens: number | null;
  provider_cache_write_tokens: number | null;
  provider_output_tokens: number | null;
  provider_input_cost_usd: string | null;
  provider_cache_read_cost_usd: string | null;
  provider_cache_write_cost_usd: string | null;
  provider_output_cost_usd: string | null;
  provider_cost_usd: string | null;
  provider_pricing_known: boolean;
  usage_estimated: boolean;
};

export type RoutingBillingFinalizationPayload = {
  request_id: string;
  organization_id: string;
  billing_policy_version: BillingAdmissionStamp["billingPolicyVersion"];
  event_schema_version: 1;
  provider_attempts: RoutingBillingProviderAttemptFacts[];
  benchmark_replay_cost_usd: string | null;
  benchmark_pricing_known: boolean;
  terminal_outcome: RoutingBillingTerminalOutcome;
  admitted_at: string;
  finalized_at: string;
};

export type FrozenRoutingBillingTerminal = {
  readPayload(): RoutingBillingFinalizationPayload;
  /** Resolve once the canonical charge is durably enqueued; reject otherwise. */
  persist(): Promise<void>;
  /** Like persist, but report a failure once instead of rejecting. */
  persistBestEffort(): Promise<void>;
};

type BillingFinalizationIdentity = {
  requestId: string;
  organizationId: string;
  admission: BillingAdmissionStamp;
};

/**
 * The admission stamp an admitting resolve returned. resolveRouter already
 * validates the pair; this keeps callers free of optional admission state.
 */
export function admissionStampFrom(credentials: ResolvedRouter): BillingAdmissionStamp {
  const billingPolicyVersion = credentials.billing_policy_version;
  const admittedAt = credentials.admitted_at;
  if (billingPolicyVersion === null || billingPolicyVersion === undefined || !admittedAt) {
    throw new Error("Admitting router resolution omitted its billing stamp.");
  }
  return { billingPolicyVersion, admittedAt };
}

/**
 * One request-scoped terminal register. The first terminal facts and timestamp
 * win; every later response hook, catch, or duplicate provider terminal event
 * observes the same serialized bytes and shares one Cloud Tasks enqueue.
 */
export class RoutingBillingFinalization {
  private terminal: FrozenRoutingBillingTerminal | null = null;
  private durability: Promise<void> | null = null;
  private bestEffort: Promise<void> | null = null;

  constructor(private readonly identity: BillingFinalizationIdentity) {}

  freeze(
    terminalOutcome: RoutingBillingTerminalOutcome,
    providerAttempts: readonly RoutingBillingProviderAttemptFacts[],
    benchmarkReplayCostUsd: number | null,
  ): FrozenRoutingBillingTerminal {
    if (this.terminal !== null) return this.terminal;
    const finalizedAt = finalizedAtFor(this.identity.admission.admittedAt);
    const benchmarkCost = nonnegativeMoney(benchmarkReplayCostUsd);
    const payload: RoutingBillingFinalizationPayload = {
      request_id: this.identity.requestId,
      organization_id: this.identity.organizationId,
      billing_policy_version: this.identity.admission.billingPolicyVersion,
      event_schema_version: BILLING_EVENT_SCHEMA_VERSION,
      provider_attempts: [...providerAttempts],
      benchmark_replay_cost_usd: benchmarkCost,
      benchmark_pricing_known: benchmarkCost !== null,
      terminal_outcome: terminalOutcome,
      admitted_at: this.identity.admission.admittedAt,
      finalized_at: finalizedAt,
    };
    const serializedPayload = JSON.stringify(payload);
    const terminal: FrozenRoutingBillingTerminal = {
      readPayload: () =>
        JSON.parse(serializedPayload) as RoutingBillingFinalizationPayload,
      persist: () => this.#ensureDurable(serializedPayload),
      persistBestEffort: () => this.#ensureDurableBestEffort(serializedPayload),
    };
    this.terminal = terminal;
    return terminal;
  }

  #ensureDurable(serializedPayload: string): Promise<void> {
    if (this.identity.admission.billingPolicyVersion === "legacy") {
      return Promise.resolve();
    }
    this.durability ??= enqueueRoutingBillingFinalizationTask(
      this.identity.requestId,
      serializedPayload,
    ).catch(async (enqueueError: unknown) => {
      // Cloud Tasks exhausted its retries. The finalize handler is idempotent
      // by request id, so hand it the same payload directly instead of
      // leaving the lease to the sweep and the charge to nobody.
      try {
        await deliverFinalizationDirectly(serializedPayload);
      } catch {
        throw enqueueError;
      }
    });
    trackBackgroundTelemetry(this.durability);
    return this.durability;
  }

  #ensureDurableBestEffort(serializedPayload: string): Promise<void> {
    this.bestEffort ??= this.#ensureDurable(serializedPayload).catch(
      (error: unknown) => {
        captureBillingDurabilityFailure(error, this.identity.requestId);
      },
    );
    return this.bestEffort;
  }
}

export function routingBillingProviderAttemptFacts(args: {
  provider: string;
  model: string;
  providerKeySource: ProviderKeySource;
  role: "primary" | "fallback";
  attempt: number;
  outcome: "completed" | "provider_failed" | "customer_canceled";
  providerMessage: Record<string, unknown> | null;
  usage: InteractionUsage | Record<string, unknown> | null;
  providerPricingKnown: boolean;
}): RoutingBillingProviderAttemptFacts {
  const usage = args.usage;
  const cost = usage !== null && isRecord(usage.cost) ? usage.cost : null;
  const inputCost = cost === null ? null : nonnegativeMoney(cost.input);
  const cacheReadCost = cost === null ? null : nonnegativeMoney(cost.cacheRead);
  const cacheWriteCost = cost === null ? null : nonnegativeMoney(cost.cacheWrite);
  const outputCost = cost === null ? null : nonnegativeMoney(cost.output);
  const totalCost = cost === null ? null : nonnegativeMoney(cost.total);
  const providerPricingKnown =
    args.providerPricingKnown &&
    inputCost !== null &&
    cacheReadCost !== null &&
    cacheWriteCost !== null &&
    outputCost !== null &&
    totalCost !== null;
  const costs = providerPricingKnown
    ? {
        input: inputCost,
        cacheRead: cacheReadCost,
        cacheWrite: cacheWriteCost,
        output: outputCost,
        total: totalCost,
      }
    : null;

  return {
    provider: args.provider,
    model: args.model,
    provider_key_source: args.providerKeySource,
    role: args.role,
    attempt: args.attempt,
    outcome: args.outcome,
    provider_request_id: providerRequestId(args.providerMessage),
    provider_input_tokens: nonnegativeTokenCount(usage?.input),
    provider_cache_read_tokens: nonnegativeTokenCount(usage?.cacheRead),
    provider_cache_write_tokens: nonnegativeTokenCount(usage?.cacheWrite),
    provider_output_tokens: nonnegativeTokenCount(usage?.output),
    provider_input_cost_usd: costs?.input ?? null,
    provider_cache_read_cost_usd: costs?.cacheRead ?? null,
    provider_cache_write_cost_usd: costs?.cacheWrite ?? null,
    provider_output_cost_usd: costs?.output ?? null,
    provider_cost_usd: costs?.total ?? null,
    provider_pricing_known: providerPricingKnown,
    usage_estimated:
      usage !== null && (usage as Record<string, unknown>).estimated === true,
  };
}

export function captureBillingDurabilityFailure(
  error: unknown,
  requestId: string,
  routerId?: string,
): void {
  captureOperationalError(error, {
    code: "billing_finalization_failed",
    requestId,
    routerId,
  });
}

function providerRequestId(message: Record<string, unknown> | null): string | null {
  return message !== null &&
    typeof message.responseId === "string" &&
    message.responseId.length > 0
    ? message.responseId
    : null;
}

function nonnegativeMoney(value: unknown): string | null {
  const number = finiteNumber(value);
  return number === null || number < 0 ? null : String(number);
}

function nonnegativeTokenCount(value: unknown): number | null {
  const count = tokenCount(value);
  return count === null || count < 0 ? null : count;
}

function finalizedAtFor(admittedAt: string): string {
  const now = Date.now();
  const admittedAtMs = Date.parse(admittedAt);
  // Date.parse truncates sub-millisecond precision. If both timestamps occupy
  // the same millisecond (or control-plane time is ahead), reuse the exact
  // admission value so Python can never observe finalization before admission.
  return Number.isFinite(admittedAtMs) && now <= admittedAtMs
    ? admittedAt
    : new Date(now).toISOString();
}

const FINALIZATION_TASK_PATH = "/internal/tasks/routing-billing/finalize";

async function deliverFinalizationDirectly(serializedPayload: string): Promise<void> {
  const response = await internalBackendFetch(FINALIZATION_TASK_PATH, serializedPayload);
  if (!response.ok) {
    throw new Error(`Direct billing finalization failed with HTTP ${response.status}.`);
  }
}
