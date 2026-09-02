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
import {
  captureOperationalError,
  initSentry,
  shutdownSentry,
} from "../observability/sentry";
import { DEFAULT_ROUTER_ALIAS } from "../platform/routing_contract";
import type { SelectorBackends } from "../strategies/routing";
import { selectorBackendsFromEnvironment } from "../strategies/selector_backends";
import { drainBackgroundTelemetryFor } from "../telemetry/background";
import { errorResponse, HttpError } from "./errors";
import { startHttp2Server } from "./http2_server";

const port = Number(process.env.PORT ?? "8080");
const GRACEFUL_SERVER_STOP_TIMEOUT_MS = 5_000;
const SHUTDOWN_POLL_INTERVAL_MS = 25;
const FORCE_STOP_SETTLE_TIMEOUT_MS = 250;
// Cloud Run sends SIGKILL after 10 seconds. Reserve the final 2 seconds for
// concurrent PostHog/Sentry close and 500ms for process scheduling.
const SHUTDOWN_WORK_TIMEOUT_MS = 7_500;

type ShutdownServer = Pick<
  ReturnType<typeof Bun.serve>,
  "pendingRequests" | "pendingWebSockets" | "stop"
>;

type StoppableServer = {
  stop(force?: boolean): Promise<void>;
};

export function createRequestHandler(
  selectorBackends: SelectorBackends,
  acceptingRequests: () => boolean = () => true,
) {
  return async function handleRequest(request: Request): Promise<Response> {
    const url = new URL(request.url);
    if (!acceptingRequests()) {
      return errorResponse(
        new HttpError(
          503,
          "Routing server is shutting down.",
          "server_shutting_down",
        ),
      );
    }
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
  acceptingRequests: () => boolean = () => true,
) {
  const handler = createRequestHandler(selectorBackends, acceptingRequests);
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
  let acceptingRequests = true;
  const server = startServer(
    port,
    selectorBackendsFromEnvironment(process.env),
    () => acceptingRequests,
  );
  installShutdownHandlers(server, () => {
    acceptingRequests = false;
  });
  console.log(`dari-routing-backend listening on ${port}`);
}

function installShutdownHandlers(
  server: StoppableServer,
  beginShutdown: () => void,
): void {
  let shuttingDown = false;
  const shutdown = async (signal: NodeJS.Signals): Promise<void> => {
    if (shuttingDown) return;
    shuttingDown = true;
    beginShutdown();
    const workDeadlineAtMs = performance.now() + SHUTDOWN_WORK_TIMEOUT_MS;
    console.info("routing server shutting down", JSON.stringify({ signal }));
    try {
      if (isBunShutdownServer(server)) {
        await stopServerForShutdown(server);
      } else {
        await stopGenericServerForShutdown(server);
      }
    } finally {
      const drain = await drainBackgroundTelemetryFor(
        Math.max(0, workDeadlineAtMs - performance.now()),
      );
      if (drain.remainingTaskCount > 0) {
        const error = new Error(
          `Routing shutdown abandoned ${drain.remainingTaskCount} background task(s).`,
        );
        console.warn(
          "routing server background drain timed out",
          JSON.stringify({ remaining_task_count: drain.remainingTaskCount }),
        );
        captureOperationalError(error, { code: "background_drain_timeout" });
      }
      await Promise.all([shutdownPostHog(), shutdownSentry()]);
      process.exit(0);
    }
  };

  process.once("SIGTERM", () => void shutdown("SIGTERM"));
  process.once("SIGINT", () => void shutdown("SIGINT"));
}

function isBunShutdownServer(server: StoppableServer): server is ShutdownServer {
  return "pendingRequests" in server && "pendingWebSockets" in server;
}

async function stopGenericServerForShutdown(
  server: StoppableServer,
  gracefulTimeoutMs: number = GRACEFUL_SERVER_STOP_TIMEOUT_MS,
  forceStopSettleTimeoutMs: number = FORCE_STOP_SETTLE_TIMEOUT_MS,
): Promise<void> {
  const gracefulOutcome = await Promise.race([
    server.stop(false).then(
      () => "stopped" as const,
      (error: unknown) => {
        reportServerStopFailure(error);
        return "failed" as const;
      },
    ),
    Bun.sleep(gracefulTimeoutMs).then(() => "timed_out" as const),
  ]);
  if (gracefulOutcome !== "timed_out") return;

  const forcedOutcome = await Promise.race([
    server.stop(true).then(
      () => "stopped" as const,
      (error: unknown) => {
        reportServerStopFailure(error);
        return "failed" as const;
      },
    ),
    Bun.sleep(forceStopSettleTimeoutMs).then(() => "timed_out" as const),
  ]);
  if (forcedOutcome === "timed_out") {
    reportServerStopFailure(
      new Error("Routing server force-stop settlement timed out."),
    );
  }
}

export async function stopServerForShutdown(
  server: ShutdownServer,
  forceAfterMs: number = GRACEFUL_SERVER_STOP_TIMEOUT_MS,
  pollIntervalMs: number = SHUTDOWN_POLL_INTERVAL_MS,
  forceStopSettleTimeoutMs: number = FORCE_STOP_SETTLE_TIMEOUT_MS,
): Promise<void> {
  const deadlineAtMs = performance.now() + Math.max(0, forceAfterMs);

  try {
    // Bun 1.3 can leave both stop(false) and a later stop(true) pending. Keep
    // accepting at the socket during the grace window but reject new work in
    // the request handler, then make stop(true) the sole stop call. Awaiting it
    // ensures active-stream cancellation has registered its finalizers before
    // the background drain begins.
    while (server.pendingRequests > 0 || server.pendingWebSockets > 0) {
      const remainingMs = deadlineAtMs - performance.now();
      if (remainingMs <= 0) break;
      await Bun.sleep(Math.min(pollIntervalMs, remainingMs));
    }
    const stopOutcome = await Promise.race([
      server.stop(true).then(
        () => "stopped" as const,
        (error: unknown) => {
          reportServerStopFailure(error);
          return "failed" as const;
        },
      ),
      Bun.sleep(forceStopSettleTimeoutMs).then(() => "timed_out" as const),
    ]);
    if (stopOutcome === "timed_out") {
      reportServerStopFailure(
        new Error("Routing server force-stop settlement timed out."),
      );
    }
  } catch (error) {
    reportServerStopFailure(error);
  }
}

function reportServerStopFailure(error: unknown): void {
  console.warn(
    "routing server shutdown failed",
    error instanceof Error ? error.name : "UnknownError",
  );
  captureOperationalError(error, { code: "server_force_stop_failed" });
}
