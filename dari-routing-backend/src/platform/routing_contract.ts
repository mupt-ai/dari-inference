// Stable public identity for the standard /v1 router. Must match
// DEFAULT_ROUTER_ALIAS in agent_host.contracts.routing_api; the deploy-versioned
// backend catalog validates that its default-router entry uses this exact alias.
export const DEFAULT_ROUTER_ALIAS = "default";

// Must match ROUTING_PREFIX_HASHES_MAX_COUNT in
// dari-backend/libs/contracts/src/agent_host/contracts/routing_api.py.
export const ROUTING_PREFIX_HASHES_MAX_COUNT = 200;

// Provider prompt caches expire after ~5 minutes. Resolve returns prefix
// hits up to the control plane's conversation lookback; hits older than this
// window are conversation-identity-only and must not feed cache-warmth
// estimation. Must stay in sync with ROUTING_PREFIX_FRESHNESS in
// dari-backend/libs/application/src/agent_host/application/routing.py.
export const ROUTING_PREFIX_WARMTH_WINDOW_MS = 5 * 60 * 1000;
