import { captureOperationalError } from "../observability/sentry";
import { internalBackendFetch } from "../platform/internal_backend";
import type { SubscriptionUsageLimit } from "../providers/subscription_limits";

/**
 * Persist that a user's personal subscription is exhausted so the next
 * resolve swaps in the router's fallback instead of paying for the same
 * rejected round trip. Awaited by the caller, but never fails the request:
 * the provider already refused, and the fallback model still runs.
 */
export async function reportSubscriptionUnavailable(args: {
  userId: string;
  limit: SubscriptionUsageLimit;
}): Promise<void> {
  try {
    const response = await internalBackendFetch("/internal/routing/subscriptions/unavailable", {
      user_id: args.userId,
      oauth_provider: args.limit.oauthProvider,
      unavailable_until: args.limit.resetsAt.toISOString(),
      reason: args.limit.reason,
    });
    if (!response.ok) {
      throw new Error(`subscription-unavailable ingest failed with status ${response.status}`);
    }
  } catch (error) {
    console.error("subscription-unavailable ingest failed", error);
    captureOperationalError(error, { code: "subscription_unavailable_ingest_failed" });
  }
}
