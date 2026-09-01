import {
  handleResponses,
  handleResponsesWebSocketFallback,
} from "../ingress/codex";
import { handleModels } from "../ingress/models";
import { handleChatCompletions } from "../ingress/chat_completions";
import { handleAnthropicMessages } from "../ingress/anthropic_messages";
import { handleAutoRouterSelect } from "../ingress/auto_router";
import {
  initPostHog,
  shutdownPostHog,
} from "../observability/posthog";
import { initSentry, shutdownSentry } from "../observability/sentry";
import { DEFAULT_ROUTER_ALIAS } from "../platform/routing_contract";
import type { SelectorBackends } from "../strategies/routing";
import { selectorBackendsFromEnvironment } from "../strategies/selector_backends";
import { drainBackgroundTelemetry } from "../telemetry/background";
import { errorResponse, HttpError } from "./errors";
import { startHttp2Server } from "./http2_server";

const port = Number(process.env.PORT ?? "8080");

export function createRequestHandler(selectorBackends: SelectorBackends) {
  return async function handleRequest(request: Request): Promise<Response> {
    const url = new URL(request.url);
    if (
      request.method === "GET" &&
      (url.pathname === "/healthz" || url.pathname === "/health")
    ) {
      return Response.json({ status: "ok" });
    }
    // Claude Code probes this first-party endpoint before its Messages call
    // when ANTHROPIC_BASE_URL points at a compatible gateway.
    if (request.method === "HEAD" && url.pathname === "/api/hello") {
      return new Response(null, { status: 200 });
    }

    const endpoint = routedEndpoint(url.pathname);
    if (endpoint?.protocol === "chat" && request.method === "POST") {
      return await handleChatCompletions(
        request,
        endpoint.routerId,
        selectorBackends,
      );
    }
    if (endpoint?.protocol === "responses") {
      if (request.method === "GET") return handleResponsesWebSocketFallback();
      if (request.method === "POST") {
        return await handleResponses(
          request,
          endpoint.routerId,
          selectorBackends,
        );
      }
    }
    if (endpoint?.protocol === "messages" && request.method === "POST") {
      return await handleAnthropicMessages(
        request,
        endpoint.routerId,
        selectorBackends,
      );
    }
    if (endpoint?.protocol === "models" && request.method === "GET") {
      return await handleModels(request, endpoint.routerId);
    }

    if (url.pathname === "/v1/auto-router/select" && request.method === "POST") {
      return await handleAutoRouterSelect(request, selectorBackends);
    }

    return errorResponse(new HttpError(404, "Not found", "not_found"));
  };
}

type RoutedEndpoint = {
  routerId: string;
  protocol: "chat" | "responses" | "messages" | "models";
};

function routedEndpoint(pathname: string): RoutedEndpoint | null {
  const defaultProtocol = protocolForSuffix(pathname, "/v1");
  if (defaultProtocol !== null) {
    return { routerId: DEFAULT_ROUTER_ALIAS, protocol: defaultProtocol };
  }
  const match = pathname.match(
    /^\/([^/]+)(?:\/v1)?\/(chat\/completions|responses|messages|models)$/,
  );
  if (match === null) return null;
  return {
    routerId: match[1],
    protocol: protocolForRoute(match[2]),
  };
}

function protocolForSuffix(
  pathname: string,
  prefix: string,
): RoutedEndpoint["protocol"] | null {
  if (pathname === `${prefix}/chat/completions`) return "chat";
  if (pathname === `${prefix}/responses`) return "responses";
  if (pathname === `${prefix}/messages`) return "messages";
  if (pathname === `${prefix}/models`) return "models";
  return null;
}

function protocolForRoute(route: string): RoutedEndpoint["protocol"] {
  if (route === "chat/completions") return "chat";
  if (route === "responses") return "responses";
  if (route === "messages") return "messages";
  if (route === "models") return "models";
  throw new Error(`Unsupported routed endpoint: ${route}`);
}

export function startServer(
  listenPort: number = port,
  selectorBackends: SelectorBackends = selectorBackendsFromEnvironment(
    process.env,
  ),
) {
  const handler = createRequestHandler(selectorBackends);
  if (process.env.DARI_ROUTING_HTTP2 === "1") {
    return startHttp2Server(listenPort, handler);
  }

  // The selector runs before the first response byte, and routed models can
  // remain silent while reasoning. Disable Bun's default 10s idle timeout;
  // clients and infrastructure still bound total request lifetime.
  return Bun.serve({
    port: listenPort,
    fetch: handler,
    idleTimeout: 0,
  });
}

if (import.meta.main) {
  initSentry();
  initPostHog();
  const server = startServer();
  installShutdownHandlers(server);
  console.log(`dari-routing-backend listening on ${port}`);
}

function installShutdownHandlers(
  server: { stop(force?: boolean): Promise<void> },
): void {
  let shuttingDown = false;
  const shutdown = async (signal: NodeJS.Signals): Promise<void> => {
    if (shuttingDown) return;
    shuttingDown = true;
    console.info("routing server shutting down", JSON.stringify({ signal }));
    let forceStopTimer: ReturnType<typeof setTimeout> | undefined;
    try {
      const forceStop = new Promise<void>((resolve) => {
        forceStopTimer = setTimeout(() => {
          void server.stop(true).then(resolve);
        }, 5_000);
      });
      await Promise.race([
        server.stop(false),
        forceStop,
      ]);
    } catch (error) {
      console.warn(
        "routing server shutdown failed",
        error instanceof Error ? error.name : "UnknownError",
      );
    } finally {
      if (forceStopTimer !== undefined) clearTimeout(forceStopTimer);
      await drainBackgroundTelemetry();
      await Promise.all([shutdownPostHog(), shutdownSentry()]);
      process.exit(0);
    }
  };

  process.once("SIGTERM", () => void shutdown("SIGTERM"));
  process.once("SIGINT", () => void shutdown("SIGINT"));
}
