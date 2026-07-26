// Stable public identity for the standard /v1 router. Must match
// DEFAULT_ROUTER_ALIAS in agent_host.contracts.routing_api; the deploy-versioned
// backend catalog validates that its default-router entry uses this exact alias.
export const DEFAULT_ROUTER_ALIAS = "default";

// Must match ROUTING_PREFIX_HASHES_MAX_COUNT in
// dari-backend/libs/contracts/src/agent_host/contracts/routing_api.py.
export const ROUTING_PREFIX_HASHES_MAX_COUNT = 200;
