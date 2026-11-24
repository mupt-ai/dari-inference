import { isRecord } from "@mupt-ai/dari-router/policy-engine";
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
  RequestRecord,
  ResolveRouterRequest,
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
import { hostedLink, hostedLinkStore, hostedLinkUsers } from "./hosted_link";
import { subscriptionOAuthProviderFor } from "@mupt-ai/dari-gateway/providers/subscription_limits";
import { internalBackendFetch } from "./internal_backend";
import { hostedSubscriptions, type HostedSubscriptions } from "./hosted_subscriptions";
import { sharedRoutingDb } from "../db/client";
import { credentialCipher } from "../credentials/cipher";
import { composeResolve, type ResolveDeps, type ResolveOutcome, type ResolvePayload } from "../resolve/resolve";
import { resolveMode, shadowResolve } from "../resolve/shadow";
import { ReportError } from "../store/routing_report";
import { routingIngestFromDb, type RoutingIngest } from "./hosted_ingest";
import { routingStateFromDb } from "../store/routing_state";

/** The hosted Dari platform: Postgres, the control plane's internal API, Sentry, and PostHog. */
export function createHostedPlatform(
  subscriptions: HostedSubscriptions = hostedSubscriptions(sharedRoutingDb),
): GatewayPlatform {
  return {
    accountsUrl: "https://app.dari.dev/credentials",
    resolveRouter,
    ...routingStateFromDb(sharedRoutingDb),
    markSubscriptionUnavailable: markSubscriptionUnavailable(subscriptions),
    nextSubscription: nextSubscription(subscriptions),
    recordSubscriptionUsage: recordSubscriptionUsage(subscriptions),
    ...hostedReporting(routingIngestFromDb(sharedRoutingDb)),
    captureRequestError,
    captureOperationalError,
    link: hostedLink,
  };
}

export const hostedPlatform: GatewayPlatform = createHostedPlatform();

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
  const body: ResolvePayload = {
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

  const outcome = await resolveOutcome(args.routerId, body);
  if (outcome.status !== 200) {
    if (outcome.status === 401) {
      throw new HttpError(401, "Missing or invalid router/API key.", "routing_key_resolution_failed");
    }
    const expected = expectedResolutionError(outcome, args, grant);
    if (expected) throw expected;
    throw new HttpError(502, "Router resolution failed.", "routing_key_resolution_failed");
  }
  const resolved = outcome.body;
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

let resolveDepsCache: ResolveDeps | undefined;

function resolveDeps(): ResolveDeps {
  resolveDepsCache ??= {
    db: sharedRoutingDb(),
    cipher: credentialCipher(),
    fetch: (url, init) => fetch(url, init),
    env: process.env,
  };
  return resolveDepsCache;
}

/**
 * The control plane's answer to resolve, or (DARI_ROUTING_RESOLVE_MODE)
 * the one composed here from Postgres; in shadow mode the control plane's is
 * served and the composed one only compared.
 */
async function resolveOutcome(routerId: string, body: ResolvePayload): Promise<ResolveOutcome> {
  const mode = resolveMode();
  if (mode === "direct") {
    try {
      return await composeResolve(routerId, body, resolveDeps());
    } catch (error) {
      if (error instanceof HttpError) throw error;
      captureOperationalError(error, { code: "routing_resolve_failed", routerId });
      throw new HttpError(502, "Router resolution failed.", "routing_key_resolution_failed");
    }
  }
  const python = await pythonResolve(routerId, body);
  if (mode === "shadow") {
    void shadowResolve(routerId, python, () => composeResolve(routerId, body, { ...resolveDeps(), readOnly: true }));
  }
  return python;
}

async function pythonResolve(routerId: string, body: ResolvePayload): Promise<ResolveOutcome> {
  let response: Response;
  try {
    // Resolve is a read on the client's critical path: one more attempt
    // turns a single slow or dropped control-plane call into a slow success.
    response = await internalBackendFetch(
      `/internal/routing/routers/${encodeURIComponent(routerId)}/resolve`,
      body,
      { attempts: 2 },
    );
  } catch (error) {
    if (error instanceof HttpError) throw error;
    throw new HttpError(502, "Router resolution failed.", "routing_key_resolution_failed");
  }
  let payload: unknown = null;
  try {
    payload = await response.json();
  } catch {
    // A 200 without a JSON body fails the shape check below.
  }
  return { status: response.status, body: payload };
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

function expectedResolutionError(
  outcome: ResolveOutcome,
  args: ResolveRouterRequest,
  grant: { pins?: readonly { model: string }[] } | null,
): HttpError | null {
  if (outcome.status !== 424 && outcome.status !== 503) return null;
  const payload = outcome.body;
  if (!isRecord(payload) || !isRecord(payload.detail)) return null;
  const code = payload.detail.code;
  const message = payload.detail.message;
  if (outcome.status === 503) {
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

/**
 * Persist that a user's personal subscription is exhausted so the next
 * resolve serves their next connected subscription, or the model's API
 * credential when none is left and the router allows subscription API
 * fallback for it. A model hold tries the other subscriptions for that model
 * without moving the provider's other models off the active plan.
 */
function markSubscriptionUnavailable(subscriptions: HostedSubscriptions) {
  return async (hold: SubscriptionHold): Promise<boolean> =>
    await subscriptions.markUnavailable({
      userId: hold.userId,
      provider: hold.limit.oauthProvider,
      until: hold.limit.resetsAt,
      reason: hold.limit.reason,
      ...(hold.credentialId ? { credentialId: hold.credentialId } : {}),
      // A limit on one model holds only that model on the subscription.
      ...(hold.limit.model !== undefined ? { model: hold.limit.model } : {}),
      // A Link grant fails over only among the plans the user granted.
      ...(hold.linkGrantId !== undefined ? { linkGrantId: hold.linkGrantId } : {}),
    });
}

function nextSubscription(subscriptions: HostedSubscriptions) {
  return async (request: NextSubscriptionRequest): Promise<NextSubscription | undefined> => {
    const provider = subscriptionOAuthProviderFor(request.provider, "subscription");
    if (provider === null) return undefined;
    return await subscriptions.next({
      userId: request.userId,
      provider,
      model: request.model,
      ...(request.linkGrantId === undefined ? {} : { linkGrantId: request.linkGrantId }),
    });
  };
}

// Claude Code and Codex plans report usage on every response; one write per
// subscription a minute keeps what users see current without a write per
// request.
const SUBSCRIPTION_USAGE_INTERVAL_MS = 60_000;

export function recordSubscriptionUsage(subscriptions: HostedSubscriptions) {
  const sentAt = new Map<string, number>();
  return async (report: SubscriptionUsageReport, now = Date.now()): Promise<void> => {
    const last = sentAt.get(report.credentialId);
    if (last !== undefined && now - last < SUBSCRIPTION_USAGE_INTERVAL_MS) return;
    sentAt.set(report.credentialId, now);
    await subscriptions.recordUsage(report);
  };
}

/** Billing and the request log, written straight to the control plane's database. */
export function hostedReporting(ingest: RoutingIngest): Pick<GatewayPlatform, "recordUsage" | "recordRequest"> {
  return {
    async recordUsage(usage) {
      // Request tags attribute embedded usage; the usage record has no
      // field for them.
      const { tags: _tags, ...payload } = usage;
      await ingest.recordUsage(payload);
    },
    recordRequest(record) {
      captureRouterOutcome({ distinctId: record.distinctId, properties: record.summary });
      const requestReport = reportRoutingRequest(ingest, record.row);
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
                ? processConversationTitleTask(requestRecordId, titleTask, {
                    eligible: ingest.eligibleTitle,
                    report: ingest.recordTitle,
                  })
                : undefined,
            )
            .catch(() => {
              console.error("conversation title report failed");
            }),
        );
      }
    },
  };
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

// Pause before the one retry of a failed report.
const REPORT_RETRY_DELAY_MS = 250;

async function reportRoutingRequest(ingest: RoutingIngest, row: Record<string, unknown>): Promise<string | null> {
  // The report is stored as its JSON form: undefined fields drop and
  // non-finite numbers become null, as they did on the wire.
  let payload: unknown;
  try {
    payload = JSON.parse(boundedIngestBody(row));
  } catch (error) {
    console.error("routing log ingest failed", error);
    return null;
  }
  for (let attempt = 1; ; attempt += 1) {
    try {
      return await ingest.recordRequest(payload);
    } catch (error) {
      // A repeated request ID returns the stored row, so one retry after a
      // busy pool or a dropped connection cannot duplicate the record or its
      // fee. A refused report would only be refused again.
      if (attempt >= 2 || error instanceof ReportError) {
        console.error("routing log ingest failed", error);
        return null;
      }
      await new Promise((resolve) => setTimeout(resolve, REPORT_RETRY_DELAY_MS));
    }
  }
}
