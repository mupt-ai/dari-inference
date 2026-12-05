import { PostHog, type PostHogOptions } from "posthog-node";

import type { LinkEvent, RequestSummary } from "@mupt-ai/dari-gateway/platform/platform";
import { isRecord } from "@mupt-ai/dari-router/policy-engine";

const DEFAULT_POSTHOG_HOST = "https://us.i.posthog.com";
const ORGANIZATION_GROUP_TYPE = "organization";
const SHUTDOWN_TIMEOUT_MS = 2_000;

export type PostHogClient = Pick<PostHog, "capture" | "_shutdown">;

type PostHogFactory = (
  apiKey: string,
  options: PostHogOptions,
) => PostHogClient;

let client: PostHogClient | null = null;

export function initPostHog(
  env: Record<string, string | undefined> = process.env,
  factory: PostHogFactory = (apiKey, options) => new PostHog(apiKey, options),
): boolean {
  if (client !== null) return true;
  const apiKey = env.POSTHOG_API_KEY?.trim();
  if (!apiKey) {
    console.info("telemetry.posthog_disabled");
    return false;
  }

  const host =
    env.POSTHOG_HOST?.trim().replace(/\/+$/, "") || DEFAULT_POSTHOG_HOST;
  client = factory(apiKey, {
    host,
    flushAt: 20,
    flushInterval: 10_000,
    requestTimeout: 2_000,
    fetchRetryCount: 1,
    disableGeoip: true,
    disableRemoteFeatureFlags: true,
    preloadFeatureFlags: false,
    enableExceptionAutocapture: false,
  });
  console.info(
    "telemetry.posthog_initialized",
    JSON.stringify({ host, service: "dari-routing-backend" }),
  );
  return true;
}

// A synced log row does not say how many candidates the router weighed.
type RouterOutcome = Omit<RequestSummary, "candidate_count"> & { candidate_count: number | null };

export function captureRouterOutcome(args: {
  distinctId: string;
  properties: RouterOutcome;
  // Set for a Dari Link token's request.
  link?: { grantId: string; appId: string | null };
}): void {
  if (client === null) return;
  const event =
    args.properties.status === "completed"
      ? "router.request_completed"
      : args.properties.status === "aborted"
        ? "router.request_aborted"
        : "router.request_failed";
  try {
    const properties = args.properties;
    client.capture({
      distinctId: args.distinctId,
      event,
      properties: {
        request_id: properties.request_id,
        organization_id: properties.organization_id,
        router_id: properties.router_id,
        api_key_id: properties.api_key_id,
        source_protocol: properties.source_protocol,
        request_kind: properties.request_kind,
        status: properties.status,
        error_code: properties.error_code,
        stream: properties.stream,
        zdr: properties.zdr,
        strategy: properties.strategy,
        selected_model: properties.selected_model,
        selected_provider: properties.selected_provider,
        selected_reasoning_effort: properties.selected_reasoning_effort,
        next_model: properties.next_model,
        next_reasoning_effort: properties.next_reasoning_effort,
        provider_key_source: properties.provider_key_source,
        message_count: properties.message_count,
        tool_count: properties.tool_count,
        candidate_count: properties.candidate_count,
        provider_attempt_count: properties.provider_attempt_count,
        prefix_match_depth: properties.prefix_match_depth,
        prefix_warm_tokens: properties.prefix_warm_tokens,
        selector_latency_ms: properties.selector_latency_ms,
        provider_latency_ms: properties.provider_latency_ms,
        total_latency_ms: properties.total_latency_ms,
        input_tokens: properties.input_tokens,
        cache_read_tokens: properties.cache_read_tokens,
        cache_write_tokens: properties.cache_write_tokens,
        output_tokens: properties.output_tokens,
        total_tokens: properties.total_tokens,
        total_cost_usd: properties.total_cost_usd,
        cost_source: properties.cost_source,
        pricing_known: properties.pricing_known,
        ...(args.link === undefined ? {} : { link_grant_id: args.link.grantId, link_app_id: args.link.appId }),
        service: "dari-routing-backend",
        $process_person_profile: false,
      },
      groups: {
        [ORGANIZATION_GROUP_TYPE]: properties.organization_id,
      },
      disableGeoip: true,
    });
  } catch (error) {
    console.warn(
      "telemetry.posthog_capture_failed",
      JSON.stringify({
        event,
        error_type: error instanceof Error ? error.name : "UnknownError",
      }),
    );
  }
}

/**
 * A request a connected local gateway served, from the log row it synced
 * (`POST /v1/gateway/requests`): the same event hosted sends for a request it
 * serves. The row holds the summary's fields, some nested; it does not hold
 * the next model, the candidate count, or where the cost came from.
 */
export function captureSyncedRouterOutcome(distinctId: string, row: Record<string, unknown>): void {
  const decision = isRecord(row.decision_details) ? row.decision_details : {};
  const metadata = isRecord(row.request_metadata) ? row.request_metadata : {};
  const toolCounts = isRecord(metadata.declared_tool_counts) ? metadata.declared_tool_counts : {};
  const providerCall = isRecord(row.provider_call) ? row.provider_call : {};
  const usage = isRecord(providerCall.usage) ? providerCall.usage : {};
  const cost = Number(usage.total_cost_usd ?? Number.NaN);
  const properties = {
    request_id: row.request_id,
    organization_id: row.organization_id,
    router_id: row.router_id,
    api_key_id: row.api_key_id ?? null,
    source_protocol: row.source_protocol,
    request_kind: row.request_kind,
    status: row.status,
    error_code: row.error_code ?? null,
    stream: row.stream,
    zdr: row.zdr,
    strategy: decision.strategy ?? null,
    selected_model: row.selected_model ?? null,
    selected_provider: row.selected_provider ?? null,
    selected_reasoning_effort: decision.selected_reasoning_effort ?? null,
    next_model: null,
    next_reasoning_effort: decision.next_reasoning_effort ?? null,
    provider_key_source: row.provider_key_source ?? null,
    message_count: row.message_count,
    tool_count: typeof toolCounts.total === "number" ? toolCounts.total : 0,
    candidate_count: null,
    provider_attempt_count: Array.isArray(decision.provider_attempts) ? decision.provider_attempts.length : 0,
    prefix_match_depth: row.prefix_match_depth ?? null,
    prefix_warm_tokens: row.prefix_warm_tokens ?? null,
    selector_latency_ms: row.selector_latency_ms ?? null,
    provider_latency_ms: row.provider_latency_ms ?? null,
    total_latency_ms: row.total_latency_ms,
    input_tokens: usage.input_tokens ?? null,
    cache_read_tokens: usage.cache_read_tokens ?? null,
    cache_write_tokens: usage.cache_write_tokens ?? null,
    output_tokens: usage.output_tokens ?? null,
    total_tokens: usage.total_tokens ?? null,
    total_cost_usd: Number.isFinite(cost) ? cost : null,
    cost_source: null,
    pricing_known: usage.pricing_known ?? null,
  } as RouterOutcome;
  captureRouterOutcome({ distinctId, properties });
}

/**
 * One step of Dari Link. A signed-in user's steps are theirs; before sign-in,
 * a step belongs to its approval session, and anything else to its app, with
 * no person made for either. `link_session_id` ties one opening of the
 * approval page together across sign-in, for funnels.
 */
export function captureLinkEvent(event: LinkEvent): void {
  if (client === null) return;
  const distinctId = event.subject
    ?? (event.session !== null ? `link_session_${event.session}` : `link_app_${event.clientId ?? "none"}`);
  try {
    client.capture({
      distinctId,
      event: event.name,
      properties: {
        ...event.properties,
        link_session_id: event.session,
        link_app_id: event.clientId,
        service: "dari-routing-backend",
        ...(event.subject === null ? { $process_person_profile: false } : {}),
      },
      disableGeoip: true,
    });
  } catch (error) {
    console.warn(
      "telemetry.posthog_capture_failed",
      JSON.stringify({
        event: event.name,
        error_type: error instanceof Error ? error.name : "UnknownError",
      }),
    );
  }
}

export async function shutdownPostHog(): Promise<void> {
  const activeClient = client;
  client = null;
  if (activeClient === null) return;
  try {
    await activeClient._shutdown(SHUTDOWN_TIMEOUT_MS);
  } catch (error) {
    console.warn(
      "telemetry.posthog_shutdown_failed",
      error instanceof Error ? error.name : "UnknownError",
    );
  }
}
