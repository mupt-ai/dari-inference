import { afterEach, expect, test } from "bun:test";
import type { PostHogOptions } from "posthog-node";

import {
  captureLinkEvent,
  captureRouterOutcome,
  captureSyncedRouterOutcome,
  initPostHog,
  shutdownPostHog,
  type PostHogClient,
} from "./posthog";
import type { RequestSummary } from "@mupt-ai/dari-gateway/platform/platform";

type CapturedEvent = Parameters<PostHogClient["capture"]>[0];

afterEach(async () => {
  await shutdownPostHog();
});

test("missing or blank configuration keeps PostHog disabled", () => {
  let factoryCalled = false;
  const factory = (): PostHogClient => {
    factoryCalled = true;
    throw new Error("factory should not be called");
  };

  expect(initPostHog({}, factory)).toBe(false);
  expect(initPostHog({ POSTHOG_API_KEY: "  " }, factory)).toBe(false);
  expect(factoryCalled).toBe(false);
});

test("initialization uses bounded, privacy-safe server options", () => {
  let configured:
    | { apiKey: string; options: PostHogOptions }
    | undefined;
  const fakeClient = recordingClient([]);

  expect(
    initPostHog(
      {
        POSTHOG_API_KEY: "phc_test_key",
        POSTHOG_HOST: "https://posthog.example.test///",
      },
      (apiKey, options) => {
        configured = { apiKey, options };
        return fakeClient;
      },
    ),
  ).toBe(true);

  expect(configured).toEqual({
    apiKey: "phc_test_key",
    options: {
      host: "https://posthog.example.test",
      flushAt: 20,
      flushInterval: 10_000,
      requestTimeout: 2_000,
      fetchRetryCount: 1,
      disableGeoip: true,
      disableRemoteFeatureFlags: true,
      preloadFeatureFlags: false,
      enableExceptionAutocapture: false,
    },
  });
});

test("router outcome events contain only the explicit analytics schema", () => {
  const events: CapturedEvent[] = [];
  initPostHog(
    { POSTHOG_API_KEY: "phc_test_key" },
    () => recordingClient(events),
  );

  const properties: RequestSummary = {
    request_id: "req_1",
    organization_id: "org_1",
    router_id: "rtr_1",
    api_key_id: "oak_1",
    source_protocol: "openai_responses",
    request_kind: "user_message",
    status: "completed",
    error_code: null,
    stream: true,
    zdr: true,
    strategy: "dari",
    selected_model: "openai/gpt-5.4",
    selected_provider: "openai",
    selected_reasoning_effort: "high",
    next_model: "openai/gpt-5.4-mini",
    next_reasoning_effort: "medium",
    provider_key_source: "managed",
    message_count: 3,
    tool_count: 2,
    candidate_count: 4,
    provider_attempt_count: 1,
    prefix_match_depth: 2,
    prefix_warm_tokens: 900,
    selector_latency_ms: 21,
    provider_latency_ms: 130,
    total_latency_ms: 160,
    input_tokens: 100,
    cache_read_tokens: 20,
    cache_write_tokens: 0,
    output_tokens: 40,
    total_tokens: 160,
    total_cost_usd: 0.0042,
    cost_source: "pricing",
    pricing_known: true,
  };
  const unsafeProperties = {
    ...properties,
    messages: [{ content: "private prompt" }],
    provider_keys: { openai: "secret" },
  };
  captureRouterOutcome({
    distinctId: "usr_1",
    properties: unsafeProperties,
  });

  expect(events).toEqual([
    {
      distinctId: "usr_1",
      event: "router.request_completed",
      properties: {
        ...properties,
        service: "dari-routing-backend",
        $process_person_profile: false,
      },
      groups: { organization: "org_1" },
      disableGeoip: true,
    },
  ]);
  const serialized = JSON.stringify(events[0]);
  for (const forbidden of [
    "authorization",
    "api_key",
    "prompt",
    "messages",
    "tool_args",
    "credentials",
    "provider_keys",
  ]) {
    expect(serialized).not.toContain(`"${forbidden}"`);
  }
});

test("a request a local gateway served and synced is the same router event, read from its log row", () => {
  const events: CapturedEvent[] = [];
  initPostHog({ POSTHOG_API_KEY: "phc_test_key" }, () => recordingClient(events));

  captureSyncedRouterOutcome("usr_1", {
    request_id: "req_1",
    organization_id: "org_1",
    router_id: "rtr_1",
    api_key_id: "oak_1",
    attributed_user_id: "usr_1",
    source_protocol: "anthropic_messages",
    request_kind: "user_message",
    status: "completed",
    error_code: null,
    stream: true,
    zdr: false,
    message_count: 3,
    request_metadata: { declared_tool_counts: { total: 2 }, subscription_account: "me@example.test" },
    selected_model: "anthropic/claude-sonnet",
    selected_provider: "anthropic",
    provider_key_source: "subscription",
    prefix_match_depth: 2,
    prefix_warm_tokens: 900,
    selector_latency_ms: 21,
    provider_latency_ms: 130,
    total_latency_ms: 160,
    client_request_json: "{\"messages\":[{\"content\":\"private prompt\"}]}",
    decision_details: {
      strategy: "dari",
      selected_reasoning_effort: "high",
      next_reasoning_effort: "medium",
      provider_attempts: [{ provider: "anthropic" }],
    },
    provider_call: {
      stop_reason: "end_turn",
      usage: {
        input_tokens: 100,
        cache_read_tokens: 20,
        cache_write_tokens: 0,
        output_tokens: 40,
        total_tokens: 160,
        total_cost_usd: "0.0042",
        pricing_known: true,
      },
    },
  });

  expect(events).toEqual([{
    distinctId: "usr_1",
    event: "router.request_completed",
    properties: {
      request_id: "req_1",
      organization_id: "org_1",
      router_id: "rtr_1",
      api_key_id: "oak_1",
      source_protocol: "anthropic_messages",
      request_kind: "user_message",
      status: "completed",
      error_code: null,
      stream: true,
      zdr: false,
      strategy: "dari",
      selected_model: "anthropic/claude-sonnet",
      selected_provider: "anthropic",
      selected_reasoning_effort: "high",
      next_model: null,
      next_reasoning_effort: "medium",
      provider_key_source: "subscription",
      message_count: 3,
      tool_count: 2,
      candidate_count: null,
      provider_attempt_count: 1,
      prefix_match_depth: 2,
      prefix_warm_tokens: 900,
      selector_latency_ms: 21,
      provider_latency_ms: 130,
      total_latency_ms: 160,
      input_tokens: 100,
      cache_read_tokens: 20,
      cache_write_tokens: 0,
      output_tokens: 40,
      total_tokens: 160,
      total_cost_usd: 0.0042,
      cost_source: null,
      pricing_known: true,
      service: "dari-routing-backend",
      $process_person_profile: false,
    },
    groups: { organization: "org_1" },
    disableGeoip: true,
  }]);
});

test("a Link step is its user's once signed in, and its approval session's before, with no person made", () => {
  const events: CapturedEvent[] = [];
  initPostHog({ POSTHOG_API_KEY: "phc_test_key" }, () => recordingClient(events));
  const step = { clientId: "lnk_app", session: "sess_1", properties: { app_name: "Notes" } };

  captureLinkEvent({ ...step, name: "link.page_viewed", subject: null });
  captureLinkEvent({ ...step, name: "link.approved", subject: "usr_1" });

  expect(events.map((event) => [event.distinctId, event.properties?.$process_person_profile, event.properties?.link_session_id]))
    .toEqual([
      ["link_session_sess_1", false, "sess_1"],
      ["usr_1", undefined, "sess_1"],
    ]);
});

test("shutdown flushes once and returns PostHog to disabled state", async () => {
  let shutdownCalls = 0;
  initPostHog(
    { POSTHOG_API_KEY: "phc_test_key" },
    () => ({
      capture() {},
      async _shutdown(timeoutMs) {
        expect(timeoutMs).toBe(2_000);
        shutdownCalls += 1;
      },
    }),
  );

  await shutdownPostHog();
  await shutdownPostHog();
  expect(shutdownCalls).toBe(1);
});

function recordingClient(events: CapturedEvent[]): PostHogClient {
  return {
    capture(event) {
      events.push(event);
    },
    async _shutdown() {},
  };
}
