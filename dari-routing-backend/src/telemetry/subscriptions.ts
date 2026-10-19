import { captureOperationalError } from "../observability/sentry";
import { internalBackendFetch } from "../platform/internal_backend";
import type { SubscriptionUsageLimit } from "../providers/subscription_limits";

/**
 * Persist that a user's personal subscription is exhausted so the next
 * resolve serves their next connected subscription, or the router's fallback
 * when none is left. Awaited by the caller, but never fails the request: the
 * provider already refused. Resolves whether another subscription now serves.
 */
export async function reportSubscriptionUnavailable(args: {
  userId: string;
  credentialId: string | undefined;
  limit: SubscriptionUsageLimit;
}): Promise<boolean> {
  try {
    const response = await internalBackendFetch("/internal/routing/subscriptions/unavailable", {
      user_id: args.userId,
      oauth_provider: args.limit.oauthProvider,
      ...(args.credentialId ? { credential_id: args.credentialId } : {}),
      unavailable_until: args.limit.resetsAt.toISOString(),
      reason: args.limit.reason,
    });
    if (!response.ok) {
      throw new Error(`subscription-unavailable ingest failed with status ${response.status}`);
    }
    const body: unknown = await response.json();
    return typeof body === "object" && body !== null
      && (body as { next_available?: unknown }).next_available === true;
  } catch (error) {
    console.error("subscription-unavailable ingest failed", error);
    captureOperationalError(error, { code: "subscription_unavailable_ingest_failed" });
    return false;
  }
}
