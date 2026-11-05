import type { LeaseStore, RouterLease } from "@mupt-ai/dari-router";
import { isReasoningEffort, isRecord } from "@mupt-ai/dari-router/policy-engine";

import { internalBackendFetch } from "./internal_backend";

// Every cacheKey-bearing selection asks the store to prune; one delete per
// router per minute is plenty, since expired values already read as absent.
const PRUNE_INTERVAL_MS = 60_000;
const lastPrune = new Map<string, number>();

/**
 * One router's lease store, kept in the control plane's routing_leases table.
 * `keyPrefix` separates state that must not mix, such as shadow evaluation
 * and serving.
 */
export function hostedLeaseStore(routerId: string, keyPrefix = ""): LeaseStore {
  const leaseKey = (cacheKey: string) => `${keyPrefix}${cacheKey}`;
  const pruneScope = `${routerId}\u0000${keyPrefix}`;
  return {
    async get(cacheKey: string): Promise<RouterLease | undefined> {
      const response = await internalBackendFetch("/internal/routing/leases/lookup", {
        router_id: routerId,
        lease_key: leaseKey(cacheKey),
      });
      if (!response.ok) throw new Error(`lease lookup failed with status ${response.status}`);
      const body: unknown = await response.json();
      const lease = isRecord(body) ? body.lease : undefined;
      if (lease === null) return undefined;
      const expiresAt = isRecord(lease) && typeof lease.expires_at === "string"
        ? Date.parse(lease.expires_at)
        : Number.NaN;
      if (
        !isRecord(lease) ||
        typeof lease.model !== "string" ||
        !isReasoningEffort(lease.reasoning_effort) ||
        typeof lease.start_turn !== "number" ||
        typeof lease.turns_remaining !== "number" ||
        Number.isNaN(expiresAt)
      ) {
        throw new Error("lease lookup returned a malformed lease");
      }
      return {
        model: lease.model,
        reasoningEffort: lease.reasoning_effort,
        startTurn: lease.start_turn,
        turnsRemaining: lease.turns_remaining,
        expiresAt,
      };
    },
    async set(cacheKey: string, lease: RouterLease): Promise<void> {
      const response = await internalBackendFetch("/internal/routing/leases", {
        router_id: routerId,
        lease_key: leaseKey(cacheKey),
        model: lease.model,
        reasoning_effort: lease.reasoningEffort,
        start_turn: Math.max(0, lease.startTurn),
        turns_remaining: Math.max(0, lease.turnsRemaining),
        expires_at: new Date(lease.expiresAt).toISOString(),
      });
      if (!response.ok) throw new Error(`lease write failed with status ${response.status}`);
    },
    async delete(cacheKey: string): Promise<void> {
      const response = await internalBackendFetch("/internal/routing/leases/delete", {
        router_id: routerId,
        lease_key: leaseKey(cacheKey),
      });
      if (!response.ok) throw new Error(`lease delete failed with status ${response.status}`);
    },
    async pruneExpired(nowMs: number): Promise<void> {
      const last = lastPrune.get(pruneScope);
      if (last !== undefined && nowMs - last < PRUNE_INTERVAL_MS) return;
      lastPrune.set(pruneScope, nowMs);
      const response = await internalBackendFetch("/internal/routing/leases/prune", { router_id: routerId });
      if (!response.ok) throw new Error(`lease prune failed with status ${response.status}`);
    },
  };
}
