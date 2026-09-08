import type { Provider } from "@mupt-ai/dari-router/policy-engine";
import { randomUUID } from "node:crypto";

import { HttpError } from "../http/errors";
import { executionProviderForModel } from "../models/execution_provider";
import { captureOperationalError } from "../observability/sentry";
import { internalBackendFetch } from "../platform/internal_backend";
import type { BillingPolicyVersion, ProviderKeySource, ResolvedRouter } from "../types";
import { admissionStampFrom } from "./billing_finalization";

export type RoutingUsageContext = {
  organizationId: string;
  routerId: string;
  provider: Provider;
  model: string;
  startedAt: Date;
  billingPolicyVersion: BillingPolicyVersion;
  admittedAt: string;
};

// Gates spend that always bills org credits on org_credits_exhausted; older
// control planes omit the flag, which reads as not exhausted.
export function assertOrgCreditsForSelectionFee(billable: boolean, credentials: ResolvedRouter): void {
  if (billable && credentials.org_credits_exhausted === true) {
    throw creditExhaustedError();
  }
}

/**
 * Reject billable requests before the routing decision when every possible
 * selection would be credit-gated anyway, so exhausted orgs cannot burn
 * selector-model spend.
 */
export function assertCreditAvailableBeforeRouting(billable: boolean, credentials: ResolvedRouter): void {
  if (billable && credentials.credit_exhausted && allProviderKeysManaged(credentials)) {
    throw creditExhaustedError();
  }
}

/**
 * Decide whether this routed call bills org credits: returns the usage
 * context for billable managed-key selections and undefined otherwise.
 * Throws 402 when the selection needs a managed key while the org's
 * credits are exhausted.
 */
export function usageContextFor(args: {
  billable: boolean;
  credentials: ResolvedRouter;
  routerId: string;
  selectedModel: string;
  keySource: ProviderKeySource;
}): RoutingUsageContext | undefined {
  if (!args.billable || args.keySource !== "managed") return undefined;
  if (args.credentials.credit_exhausted) throw creditExhaustedError();
  const admission = admissionStampFrom(args.credentials);
  return {
    organizationId: args.credentials.organization_id,
    routerId: args.routerId,
    provider: executionProviderForModel(args.credentials, args.selectedModel),
    model: args.selectedModel,
    startedAt: new Date(),
    billingPolicyVersion: admission.billingPolicyVersion,
    admittedAt: admission.admittedAt,
  };
}

/**
 * Bill one managed-key routed call to the org's credits via the control
 * plane. Stream billing calls this from the protocol stream's onFinal hook; the
 * non-stream path awaits it before responding. Never throws: the provider
 * spend already happened, so a recording failure must not fail an
 * otherwise-successful completion — it is logged and reported operationally
 * instead.
 */
export async function reportRoutingUsage(context: RoutingUsageContext, message: Record<string, unknown>): Promise<void> {
  if (context.billingPolicyVersion !== "legacy") {
    reportUsageFailure(
      new Error(
        `Legacy usage reporting was suppressed for a ${context.billingPolicyVersion} admission.`,
      ),
      {
        organization_id: context.organizationId,
        router_id: context.routerId,
        model: context.model,
      },
    );
    return;
  }
  const payload = usagePayload(context, message);
  if (payload.total_cost_usd === "0") {
    console.error("Routing usage billed at zero cost; model pricing may be missing.", usageLogFields(payload));
  }
  try {
    const response = await internalBackendFetch("/internal/routing/usage", payload);
    if (!response.ok) {
      reportUsageFailure(
        new Error(`Control plane rejected routing usage with HTTP ${response.status}.`),
        payload,
      );
    }
  } catch (error) {
    reportUsageFailure(error, payload);
  }
}

function reportUsageFailure(
  error: unknown,
  payload: Record<string, unknown>,
): void {
  console.error("Routing usage not recorded.", usageLogFields(payload));
  captureOperationalError(error, {
    code: "billing_usage_report_failed",
    routerId:
      typeof payload.router_id === "string" ? payload.router_id : undefined,
  });
}

function allProviderKeysManaged(credentials: ResolvedRouter): boolean {
  const sources = Object.values(credentials.provider_key_sources ?? {});
  return sources.length > 0 && sources.every((source) => source === "managed");
}

function creditExhaustedError(): HttpError {
  return new HttpError(402, "Organization credits are exhausted.", "credit_exhausted");
}

function usagePayload(context: RoutingUsageContext, message: Record<string, unknown>): Record<string, unknown> {
  const usage = isRecord(message.usage) ? message.usage : {};
  const cost = isRecord(usage.cost) ? usage.cost : {};
  const responseId = typeof message.responseId === "string" && message.responseId ? message.responseId : undefined;
  return {
    organization_id: context.organizationId,
    router_id: context.routerId,
    provider: context.provider,
    model: context.model,
    provider_request_id: responseId ?? `routing-${randomUUID()}`,
    input_tokens: tokens(usage.input),
    cached_input_tokens: tokens(usage.cacheRead),
    output_tokens: tokens(usage.output),
    usage_estimated: usage.estimated === true,
    input_cost_usd: usd(cost.input),
    cached_input_cost_usd: usd(cost.cacheRead),
    output_cost_usd: usd(cost.output),
    total_cost_usd: usd(cost.total) ?? "0",
    billing_policy_version: context.billingPolicyVersion,
    admitted_at: context.admittedAt,
    started_at: context.startedAt.toISOString(),
    ended_at: new Date().toISOString(),
  };
}

function usageLogFields(payload: Record<string, unknown>): Record<string, unknown> {
  return {
    organization_id: payload.organization_id,
    router_id: payload.router_id,
    provider_request_id: payload.provider_request_id,
    model: payload.model,
    total_cost_usd: payload.total_cost_usd,
  };
}

function tokens(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) && value > 0 ? Math.trunc(value) : 0;
}

function usd(value: unknown): string | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? String(value) : null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
