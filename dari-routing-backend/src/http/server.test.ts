import "./server_test_fixture";

// Load case modules only after the fixture has installed the provider mock.
// The .cases.ts suffix keeps Bun from running them as independent test files.
await import("./server_routing.cases");
await import("./server_default_router.cases");
await import("./server_runtime.cases");
await import("./server_codex.cases");
await import("./server_codex_skills.cases");
await import("./server_chat_skills.cases");
await import("./server_anthropic.cases");
await import("./server_anthropic_tool_telemetry.cases");
await import("./server_anthropic_skills.cases");
await import("./server_conversation_identity.cases");
await import("./server_cache_telemetry.cases");
await import("./server_ingest_telemetry.cases");
await import("./server_activity_telemetry.cases");
await import("./server_stream_billing.cases");
await import("./server_response_cost.cases");
await import("./server_speculative.cases");
await import("./server_auto_router.cases");
await import("./server_continuation_errors.cases");
await import("./server_resolution_errors.cases");
await import("./server_subscription_limits.cases");
