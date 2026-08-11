import type {
  Provider,
  ReasoningEffort,
  RoutingStrategy,
} from "@mupt-ai/dari-router/policy-engine";
import { PostHog, type PostHogOptions } from "posthog-node";

import type { SourceProtocol } from "../interaction/types";
import type { ProviderKeySource } from "../types";

const DEFAULT_POSTHOG_HOST = "https://us.i.posthog.com";
const ORGANIZATION_GROUP_TYPE = "organization";
const SHUTDOWN_TIMEOUT_MS = 2_000;

export type RouterOutcomeProperties = {
  request_id: string;
  organization_id: string;
  router_id: string;
  api_key_id: string | null;
  source_protocol: SourceProtocol;
  request_kind: "user_message" | "tool_continuation" | "other";
  status: "completed" | "provider_error" | "selector_error" | "aborted";
  error_code: string | null;
  stream: boolean;
  zdr: boolean;
  strategy: RoutingStrategy;
  selected_model: string | null;
  selected_provider: Provider | null;
  selected_reasoning_effort: ReasoningEffort | null;
  next_model: string | null;
  next_reasoning_effort: ReasoningEffort | null;
  fallback_model: string | null;
  fallback_reasoning_effort: ReasoningEffort | null;
  provider_key_source: ProviderKeySource | null;
  message_count: number;
  tool_count: number;
  candidate_count: number;
  provider_attempt_count: number;
  prefix_match_depth: number | null;
  prefix_warm_tokens: number | null;
  selector_latency_ms: number | null;
  provider_latency_ms: number | null;
  total_latency_ms: number;
  input_tokens: number | null;
  cache_read_tokens: number | null;
  cache_write_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
  total_cost_usd: number | null;
  pricing_known: boolean | null;
};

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

export function captureRouterOutcome(args: {
  distinctId: string;
  properties: RouterOutcomeProperties;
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
        fallback_model: properties.fallback_model,
        fallback_reasoning_effort: properties.fallback_reasoning_effort,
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
        pricing_known: properties.pricing_known,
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
