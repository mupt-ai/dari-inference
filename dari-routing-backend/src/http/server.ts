import { createRequestHandler as createGatewayHandler } from "@mupt-ai/dari-gateway/http/handler";
import {
  installShutdownHandlers,
  startServer as startGatewayServer,
} from "@mupt-ai/dari-gateway/http/serve";
import type { GatewayPlatform } from "@mupt-ai/dari-gateway/platform/platform";
import type { SelectorBackend } from "@mupt-ai/dari-gateway/strategies/routing";
import { handleRequestCosts } from "../ingress/request_costs";
import { sharedRoutingDb } from "../db/client";
import {
  authorizeAutoRouterFromDb,
  handleAutoRouterSelect,
  type AutoRouterAuthorizer,
} from "../ingress/auto_router";
import { handleGatewayAccounts, handleGatewayRequests, handleGatewayRouter, handleGatewaySubscriptions } from "../ingress/gateway";
import { handleLinkAppCheck, handleLinkAppNew, handleLinkClientSecretNew } from "../ingress/link_apps";
import { handleDevicePair, handleDeviceRelay, handleDeviceUnpair } from "../ingress/link_devices";
import { relaySecret, startRelay } from "../relay/relay";
import { handleProviderKeyCheck } from "../ingress/provider_key_check";
import { initPostHog, shutdownPostHog } from "../observability/posthog";
import { initSentry, shutdownSentry } from "../observability/sentry";
import { hostedActivity } from "../platform/hosted_activity";
import { hostedPlatform } from "../platform/hosted_platform";
import { selectorBackendOrUnconfigured } from "../strategies/selector_backends";

const port = Number(process.env.PORT ?? "8080");

/**
 * The hosted routing service: the gateway's routed surface on the hosted
 * platform, plus the hosted-only request-cost lookup, Auto Router API, and
 * the control plane's provider key check and Dari Link app credentials, and
 * connected local gateways' plan and Activity sync.
 */
export function createRequestHandler(
  selectorBackend: SelectorBackend,
  platform: GatewayPlatform = hostedPlatform,
  authorizeAutoRouter: AutoRouterAuthorizer = authorizeAutoRouterFromDb(sharedRoutingDb),
) {
  const gateway = createGatewayHandler({ platform, selectorBackend });
  return async function handleRequest(request: Request): Promise<Response> {
    const url = new URL(request.url);
    if (url.pathname === "/v1/request-costs" && request.method === "POST") {
      return await handleRequestCosts(request);
    }
    if (url.pathname === "/internal/provider-keys/check" && request.method === "POST") {
      return await handleProviderKeyCheck(request);
    }
    if (url.pathname === "/internal/link/apps/new" && request.method === "POST") {
      return await handleLinkAppNew(request);
    }
    if (url.pathname === "/internal/link/apps/check" && request.method === "POST") {
      return await handleLinkAppCheck(request);
    }
    if (url.pathname === "/internal/link/client-secrets/new" && request.method === "POST") {
      return await handleLinkClientSecretNew(request);
    }
    if (url.pathname === "/v1/link/devices/pair" && request.method === "POST") {
      return await handleDevicePair(request, sharedRoutingDb);
    }
    if (url.pathname === "/v1/link/devices/unpair" && request.method === "POST") {
      return await handleDeviceUnpair(request, sharedRoutingDb);
    }
    if (url.pathname === "/v1/link/devices/relay" && request.method === "GET") {
      return await handleDeviceRelay(request, sharedRoutingDb);
    }
    if (url.pathname === "/v1/gateway/subscriptions" && request.method === "PUT") {
      return await handleGatewaySubscriptions(request);
    }
    if (url.pathname === "/v1/gateway/accounts" && request.method === "GET") {
      return await handleGatewayAccounts(request);
    }
    if (url.pathname === "/v1/gateway/router" && request.method === "GET") {
      return await handleGatewayRouter(request, null);
    }
    if (url.pathname.startsWith("/v1/gateway/routers/") && request.method === "GET") {
      return await handleGatewayRouter(request, decodeURIComponent(url.pathname.slice("/v1/gateway/routers/".length)));
    }
    if (url.pathname === "/v1/gateway/requests" && request.method === "POST") {
      return await handleGatewayRequests(request);
    }
    const gatewaySelect = /^\/v1\/gateway\/routers\/([^/]+)\/select$/.exec(url.pathname);
    if (gatewaySelect && request.method === "POST") {
      return await handleAutoRouterSelect(request, selectorBackend, authorizeAutoRouter, decodeURIComponent(gatewaySelect[1]!));
    }
    if (url.pathname === "/v1/auto-router/select" && request.method === "POST") {
      return await handleAutoRouterSelect(request, selectorBackend, authorizeAutoRouter);
    }
    return await gateway(request);
  };
}

export function startServer(
  listenPort: number = port,
  selectorBackend: SelectorBackend = selectorBackendOrUnconfigured(process.env),
  platform: GatewayPlatform = hostedPlatform,
) {
  return startGatewayServer(listenPort, createRequestHandler(selectorBackend, platform), {
    http2: process.env.DARI_ROUTING_HTTP2 === "1",
  });
}

if (import.meta.main) {
  // The same image serves the routing service and, as its own always-on
  // service, the Dari Link relay (`DARI_ROUTING_ROLE=link-relay`).
  const role = process.env.DARI_ROUTING_ROLE ?? "routing";
  initSentry();
  if (role === "link-relay") {
    const server = startRelay(port, { db: sharedRoutingDb, secret: relaySecret() });
    installShutdownHandlers(server, () => shutdownSentry());
    console.log(`dari link relay listening on ${port}`);
  } else if (role === "routing") {
    initPostHog();
    // Activity reads the control plane's database over its own connection.
    const server = startServer(port, undefined, { ...hostedPlatform, activity: hostedActivity() });
    // Cloud Run sends SIGKILL 10 seconds after SIGTERM; the shutdown budget
    // leaves time to close PostHog and Sentry.
    installShutdownHandlers(server, () => Promise.all([shutdownPostHog(), shutdownSentry()]));
    console.log(`dari-routing-backend listening on ${port}`);
  } else {
    throw new Error(`DARI_ROUTING_ROLE must be routing or link-relay, not ${JSON.stringify(role)}.`);
  }
}
