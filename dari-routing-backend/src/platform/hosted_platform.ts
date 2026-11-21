import { isReasoningEffort, isRecord } from "@mupt-ai/dari-router/policy-engine";
import { HttpError } from "@mupt-ai/dari-gateway/http/errors";
import {
  type LinkGrantedPlan,
  linkNothingServed,
  plansExhausted,
  providersUnavailable,
} from "@mupt-ai/dari-gateway/link/errors";
import type {
  GatewayPlatform,
  NextSubscription,
  NextSubscriptionRequest,
  PendingLeaseWrite,
  PrefixStateWrite,
  RequestRecord,
  ResolveRouterRequest,
  SessionPin,
  SessionPinKey,
  SubscriptionHold,
  SubscriptionUsageReport,
} from "@mupt-ai/dari-gateway/platform/platform";
import { DEFAULT_ROUTER_ALIAS, ROUTING_PREFIX_HASHES_MAX_COUNT } from "@mupt-ai/dari-gateway/platform/routing_contract";
import { linkTokenGrant } from "@mupt-ai/dari-gateway/link/service";
import { trackBackgroundTelemetry } from "@mupt-ai/dari-gateway/telemetry/background";
import type { LinkUnavailable, ResolvedRouter, SubscriptionKind } from "@mupt-ai/dari-gateway/types";
import { captureRouterOutcome } from "../observability/posthog";
import { captureOperationalError, captureRequestError } from "../observability/sentry";
import {
  conversationTitleTaskForRequest,
  processConversationTitleTask,
} from "../telemetry/conversations/title";
import { scrubSecrets } from "@mupt-ai/dari-gateway/telemetry/scrub";
import { compareRouterSelection } from "../runtime/router_shadow";
import { hostedLeaseStore } from "./hosted_lease_store";
import { hostedLink, hostedLinkStore, hostedLinkUsers } from "./hosted_link";
import { subscriptionOAuthProviderFor } from "@mupt-ai/dari-gateway/providers/subscription_limits";
import { internalBackendFetch } from "./internal_backend";

/** The hosted Dari platform: the control plane's internal API, Sentry, and PostHog. */
export const hostedPlatform: GatewayPlatform = {
  accountsUrl: "https://app.dari.dev/credentials",
  resolveRouter,
  writePrefixState,
  writePendingLease,
  readSessionPin,
  writeSessionPin,
  markSubscriptionUnavailable,
  nextSubscription,
  recordSubscriptionUsage,
  recordUsage,
  recordRequest,
  captureRequestError,
  captureOperationalError,
  link: hostedLink,
};

// The backend enforces the same limit defensively. Fingerprint lookup variants
// are already capped and ordered by their caller; this slice protects other
// internal callers from exceeding the control-plane contract.
export async function resolveRouter(args: ResolveRouterRequest): Promise<ResolvedRouter> {
  // A Dari Link token is checked here, live and within its budget; the
  // control plane serves its grant's plans.
  const grant = await linkTokenGrant(hostedLinkStore, hostedLinkUsers, args.apiKey);
  if (grant !== null && args.routerId !== DEFAULT_ROUTER_ALIAS) {
    throw new HttpError(403, "Dari Link tokens serve only the default router.", "permission_denied");
  }
  const body = {
    ...(grant === null
      ? { api_key: args.apiKey }
      : {
          link_grant: {
            id: grant.id,
            pins: grant.pins ?? null,
            tags: grant.tags ?? null,
            // The grant's plans and keys under their monthly limits.
            credential_ids: [...grant.credentialIds],
          },
        }),
    ...(args.prefixHashes?.length
      ? { prefix_hashes: args.prefixHashes.slice(-ROUTING_PREFIX_HASHES_MAX_COUNT) }
      : {}),
    ...(args.conversationId ? { conversation_id: args.conversationId } : {}),
    ...(args.includePublicEvalCatalog ? { include_public_eval_catalog: true } : {}),
    // The control plane takes only the clients a subscription is limited to.
    ...(args.clientHarness === "claude_code" || args.clientHarness === "muse_code"
      ? { client_harness: args.clientHarness }
      : {}),
  };

  let response: Response;
  try {
    // Resolve is a read on the client's critical path: one more attempt
    // turns a single slow or dropped control-plane call into a slow success.
    response = await internalBackendFetch(
      `/internal/routing/routers/${encodeURIComponent(args.routerId)}/resolve`,
      body,
      { attempts: 2 },
    );
  } catch (error) {
    if (error instanceof HttpError) throw error;
    throw new HttpError(502, "Router resolution failed.", "routing_key_resolution_failed");
  }
  if (!response.ok) {
    if (response.status === 401) {
      throw new HttpError(401, "Missing or invalid router/API key.", "routing_key_resolution_failed");
    }
    const expected = await expectedResolutionError(response, args, grant);
    if (expected) throw expected;
    throw new HttpError(502, "Router resolution failed.", "routing_key_resolution_failed");
  }
  let resolved: unknown;
  try {
    resolved = await response.json();
  } catch {
    throw new HttpError(502, "Router resolution failed.", "routing_key_resolution_failed");
  }
  if (
    !isRecord(resolved) ||
    typeof resolved.router_id !== "string" ||
    resolved.router_id.length === 0 ||
    !("api_key_id" in resolved) ||
    !("attributed_user_id" in resolved) ||
    (resolved.api_key_id !== null && typeof resolved.api_key_id !== "string") ||
    (resolved.attributed_user_id !== null && typeof resolved.attributed_user_id !== "string")
  ) {
    throw new HttpError(502, "Router resolution failed.", "routing_key_resolution_failed");
  }
  if (grant === null) return resolved as ResolvedRouter;
  const { link_granted: _, link_unserved: __, link_held: ___, ...router } = resolved;
  return { ...router, link_unavailable: linkUnavailableFrom(resolved, args) } as ResolvedRouter;
}

/**
 * Why the grant cannot serve what it cannot, from the facts the control plane
 * found (its granted plans, the providers none served, the models held at
 * their own limits), worded by the gateway as on every platform.
 */
function linkUnavailableFrom(facts: Record<string, unknown>, args: ResolveRouterRequest): Record<string, LinkUnavailable> {
  const granted = facts.link_granted;
  const unserved = facts.link_unserved;
  const held = facts.link_held;
  if (
    !Array.isArray(granted) || !granted.every((plan) => isRecord(plan) && typeof plan.kind === "string")
    || !Array.isArray(unserved) || !unserved.every((provider) => typeof provider === "string")
    || !isRecord(held) || !Object.values(held).every((kind) => typeof kind === "string")
  ) {
    throw new HttpError(502, "Router resolution failed.", "routing_key_resolution_failed");
  }
  const plans: LinkGrantedPlan[] = granted.map((plan: Record<string, unknown>) => ({
    kind: plan.kind as SubscriptionKind,
    unavailableUntil: typeof plan.unavailable_until === "string" ? new Date(plan.unavailable_until) : null,
  }));
  const unavailable = providersUnavailable(plans, unserved as string[], args.clientHarness, new Date());
  for (const [model, kind] of Object.entries(held)) unavailable[model] = plansExhausted([kind as SubscriptionKind], null);
  return unavailable;
}

async function expectedResolutionError(
  response: Response,
  args: ResolveRouterRequest,
  grant: { pins?: readonly { model: string }[] } | null,
): Promise<HttpError | null> {
  if (response.status !== 424 && response.status !== 503) return null;
  let payload: unknown;
  try {
    payload = await response.json();
  } catch {
    return null;
  }
  if (!isRecord(payload) || !isRecord(payload.detail)) return null;
  const code = payload.detail.code;
  const message = payload.detail.message;
  if (response.status === 503) {
    return code === "database_pool_exhausted"
      ? new HttpError(503, "Dari is busy. Retry shortly.", "database_pool_exhausted", undefined, { "Retry-After": "1" })
      : null;
  }
  // A grant that serves the request nothing: the gateway says why.
  if (code === "link_grant_unserved" && grant !== null) {
    return linkNothingServed(linkUnavailableFrom(payload.detail, args), grant.pins);
  }
  if (typeof message !== "string" || !message.trim()) return null;
  if (code !== "personal_subscription_unavailable") return null;
  return new HttpError(424, message, code);
}

async function writePrefixState(write: PrefixStateWrite): Promise<void> {
  const response = await internalBackendFetch("/internal/routing/prefix-entries", write);
  if (!response.ok) {
    throw new Error(`routing prefix-state ingest failed with status ${response.status}`);
  }
}

async function writePendingLease(write: PendingLeaseWrite): Promise<void> {
  const response = await internalBackendFetch("/internal/routing/prefix-entries/pending-lease", write);
  if (!response.ok) {
    throw new Error(`pending-lease ingest failed with status ${response.status}`);
  }
}

async function readSessionPin(key: SessionPinKey): Promise<SessionPin | null> {
  const response = await internalBackendFetch("/internal/routing/session-pins/lookup", {
    router_id: key.routerId,
    pin_key: key.pinKey,
  });
  if (!response.ok) {
    throw new Error(`session-pin lookup failed with status ${response.status}`);
  }
  const body: unknown = await response.json();
  const pin = isRecord(body) ? body.pin : undefined;
  if (pin === null) return null;
  if (!isRecord(pin) || typeof pin.model !== "string" || !isReasoningEffort(pin.reasoning_effort)) {
    throw new Error("session-pin lookup returned a malformed pin");
  }
  return { model: pin.model, reasoningEffort: pin.reasoning_effort };
}

async function writeSessionPin(write: SessionPinKey & SessionPin): Promise<void> {
  const response = await internalBackendFetch("/internal/routing/session-pins", {
    router_id: write.routerId,
    pin_key: write.pinKey,
    model: write.model,
    reasoning_effort: write.reasoningEffort,
  });
  if (!response.ok) {
    throw new Error(`session-pin write failed with status ${response.status}`);
  }
}

/**
 * Persist that a user's personal subscription is exhausted so the next
 * resolve serves their next connected subscription, or the model's API
 * credential when none is left and the router allows subscription API
 * fallback for it. A model hold tries the other subscriptions for that model
 * without moving the provider's other models off the active plan.
 */
export async function markSubscriptionUnavailable(hold: SubscriptionHold): Promise<boolean> {
  const response = await internalBackendFetch("/internal/routing/subscriptions/unavailable", {
    user_id: hold.userId,
    oauth_provider: hold.limit.oauthProvider,
    ...(hold.credentialId ? { credential_id: hold.credentialId } : {}),
    // A Link grant fails over only among the plans the user granted.
    ...(hold.linkGrantId !== undefined ? { link_grant_id: hold.linkGrantId } : {}),
    // A limit on one model holds only that model on the subscription.
    ...(hold.limit.model !== undefined ? { model: hold.limit.model } : {}),
    unavailable_until: hold.limit.resetsAt.toISOString(),
    reason: hold.limit.reason,
  });
  if (!response.ok) {
    throw new Error(`subscription-unavailable ingest failed with status ${response.status}`);
  }
  const body: unknown = await response.json();
  return isRecord(body) && body.next_available === true;
}

async function nextSubscription(request: NextSubscriptionRequest): Promise<NextSubscription | undefined> {
  const provider = subscriptionOAuthProviderFor(request.provider, "subscription");
  if (provider === null) return undefined;
  const response = await internalBackendFetch("/internal/routing/subscriptions/next", {
    user_id: request.userId,
    oauth_provider: provider,
    model: request.model,
    ...(request.linkGrantId === undefined ? {} : { link_grant_id: request.linkGrantId }),
  });
  if (!response.ok) throw new Error(`next subscription lookup failed with status ${response.status}`);
  const body: unknown = await response.json();
  if (!isRecord(body) || typeof body.credential_id !== "string" || typeof body.api_key !== "string") return undefined;
  return { credentialId: body.credential_id, apiKey: body.api_key };
}

// Claude Code and Codex plans report usage on every response; one write per
// subscription a minute keeps what users see current without a write per
// request.
const SUBSCRIPTION_USAGE_INTERVAL_MS = 60_000;
const subscriptionUsageSentAt = new Map<string, number>();

export async function recordSubscriptionUsage(report: SubscriptionUsageReport, now = Date.now()): Promise<void> {
  const sentAt = subscriptionUsageSentAt.get(report.credentialId);
  if (sentAt !== undefined && now - sentAt < SUBSCRIPTION_USAGE_INTERVAL_MS) return;
  subscriptionUsageSentAt.set(report.credentialId, now);
  const response = await internalBackendFetch("/internal/routing/subscriptions/usage", {
    user_id: report.userId,
    credential_id: report.credentialId,
    utilization: report.usage.utilization,
    resets_at: report.usage.resetsAt.toISOString(),
    windows: report.usage.windows.map((window) => ({
      ...(window.modelFamily === undefined ? {} : { model_family: window.modelFamily }),
      minutes: window.minutes,
      utilization: window.utilization,
      resets_at: window.resetsAt.toISOString(),
    })),
  });
  if (!response.ok) {
    throw new Error(`subscription usage ingest failed with status ${response.status}`);
  }
}

async function recordUsage(usage: Record<string, unknown>): Promise<void> {
  // Request tags attribute embedded usage; the control plane's usage contract
  // has no field for them.
  const { tags: _tags, ...payload } = usage;
  const response = await internalBackendFetch("/internal/routing/usage", payload);
  if (!response.ok) {
    throw new Error(`Control plane rejected routing usage with HTTP ${response.status}.`);
  }
}

function recordRequest(record: RequestRecord): void {
  captureRouterOutcome({ distinctId: record.distinctId, properties: record.summary });
  if (process.env.DARI_ROUTER_SHADOW === "1") trackBackgroundTelemetry(shadowRouterSelection(record));
  const requestReport = reportRoutingRequest(record.row);
  trackBackgroundTelemetry(requestReport);
  const titleTask = conversationTitleTaskForRequest({
    interaction: record.interaction,
    isNewConversation: record.isNewConversation,
    zdr: record.zdr,
    harnessConversationIdentity: record.harnessConversationIdentity,
  });
  if (titleTask !== null) {
    trackBackgroundTelemetry(
      requestReport
        .then((requestRecordId) =>
          requestRecordId
            ? processConversationTitleTask(requestRecordId, titleTask)
            : undefined,
        )
        .catch(() => {
          console.error("conversation title report failed");
        }),
    );
  }
}

// Shadow state is kept apart from serving state, so switching a router to
// router selection starts clean.
const SHADOW_LEASE_KEY_PREFIX = "shadow:";

async function shadowRouterSelection(record: RequestRecord): Promise<void> {
  try {
    const comparison = await compareRouterSelection(
      record,
      hostedLeaseStore(record.summary.router_id, SHADOW_LEASE_KEY_PREFIX),
    );
    if (comparison !== null) console.info("router shadow", JSON.stringify(comparison));
  } catch (error) {
    console.error(
      "router shadow failed",
      scrubSecrets(error instanceof Error ? error.message : String(error)),
    );
  }
}

// Matches the backend's ROUTING_INGEST_MAX_BYTES. Reports that would exceed
// it shed content fields (largest first) instead of losing the whole row:
// the request blob is the dominant term (provider request caps bound it, but
// those caps are not ours to control), then the response and selector texts.
// Metadata, usage, costs, and the prefix entry always survive. Under ZDR the
// content fields are already null, so shedding never applies.
const INGEST_MAX_BYTES = 64 * 1024 * 1024;

export function boundedIngestBody(
  payload: Record<string, unknown>,
  maxBytes: number = INGEST_MAX_BYTES
): string {
  let body = JSON.stringify(payload);
  if (Buffer.byteLength(body, "utf8") <= maxBytes) return body;
  console.error(
    "routing report exceeds ingest cap; dropping client_request_json",
    JSON.stringify({ request_id: payload.request_id ?? null })
  );
  payload = {
    ...payload,
    client_request_json: null,
    client_request_format: null,
  };
  body = JSON.stringify(payload);
  if (Buffer.byteLength(body, "utf8") <= maxBytes) return body;
  console.error(
    "routing report still exceeds ingest cap; dropping response and selector texts",
    JSON.stringify({ request_id: payload.request_id ?? null })
  );
  const selector = isRecord(payload.selector)
    ? { ...payload.selector, prompt_json: null, output_text: null }
    : payload.selector;
  return JSON.stringify({ ...payload, client_response_json: null, selector });
}

function reportRoutingRequest(payload: Record<string, unknown>): Promise<string | null> {
  // The ingest returns the existing row for a repeated request id, so a retry
  // after a timed-out attempt cannot duplicate the record or its fee.
  return internalBackendFetch("/internal/routing/requests", boundedIngestBody(payload), {
    attempts: 2,
    retryDelayMs: 250,
  })
    .then(async (response) => {
      if (!response.ok) {
        console.error(`routing log ingest failed with status ${response.status}`);
        return null;
      }
      const body: unknown = await response.json().catch(() => null);
      return isRecord(body) && typeof body.id === "string" ? body.id : null;
    })
    .catch((error) => {
      console.error("routing log ingest failed", error);
      return null;
    });
}
