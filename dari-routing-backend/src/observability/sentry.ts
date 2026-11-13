import * as Sentry from "@sentry/bun";
import type {
  BunOptions,
  ErrorEvent,
  Exception,
  StackFrame,
} from "@sentry/bun";

import { HttpError, errorCode } from "@mupt-ai/dari-gateway/http/errors";
import type {
  OperationalErrorContext,
  RequestErrorContext,
} from "@mupt-ai/dari-gateway/platform/platform";

const SERVICE = "dari-routing-backend";
const SENTRY_CLOSE_TIMEOUT_MS = 2_000;
const SAFE_TAGS = new Set([
  "service",
  "request_id",
  "router_id",
  "source_protocol",
  "error_code",
  "param",
]);

export type SentryClientApi = Pick<
  typeof Sentry,
  | "captureException"
  | "close"
  | "initWithoutDefaultIntegrations"
  | "onUncaughtExceptionIntegration"
  | "onUnhandledRejectionIntegration"
  | "withScope"
>;

let activeSdk: SentryClientApi | null = null;

export function initSentry(
  env: Record<string, string | undefined> = process.env,
  sdk: SentryClientApi = Sentry,
): boolean {
  if (activeSdk !== null) return true;
  const dsn = env.SENTRY_DSN?.trim();
  if (!dsn) {
    console.info("telemetry.sentry_disabled");
    return false;
  }

  const environment =
    env.DARI_ENV?.trim() || env.NODE_ENV?.trim() || "local";
  const release =
    env.SENTRY_RELEASE?.trim() || env.GIT_SHA?.trim() || undefined;
  sdk.initWithoutDefaultIntegrations({
    dsn,
    environment,
    release,
    sendDefaultPii: false,
    tracesSampleRate: 0,
    integrations: [
      sdk.onUncaughtExceptionIntegration(),
      sdk.onUnhandledRejectionIntegration({ mode: "warn" }),
    ],
    beforeSend: sanitizeSentryEvent,
  });
  activeSdk = sdk;
  console.info(
    "telemetry.sentry_initialized",
    JSON.stringify({ environment, release: release ?? null, service: SERVICE }),
  );
  return true;
}

export function captureRequestError(
  error: unknown,
  context: RequestErrorContext,
): void {
  const sdk = activeSdk;
  // Every 5xx is reported, not just 500. Upstream failures (selector/policy
  // service down, provider errors) surface as 502 and are the outage shape
  // that leaves the service itself healthy, so they must reach Sentry too.
  if (sdk === null) return;
  // The gateway's own request validation is a 400 we chose, so a rule
  // stricter than the upstream API it mirrors only shows up here. Report
  // those as warnings; other 4xx are the client's.
  const rejected = isGatewayValidationError(error);
  if (context.status < 500 && !rejected) return;
  const code = errorCode(error, "internal_error");
  // A subscription switch is an expected failover the client retries, and a
  // rejected customer key is theirs to fix; neither is an outage.
  if (code === "subscription_switched" || code === "provider_credential_rejected") return;

  try {
    sdk.withScope((scope) => {
      scope.setTag("service", SERVICE);
      scope.setTag("router_id", context.routerId);
      scope.setTag("source_protocol", context.sourceProtocol);
      scope.setTag("error_code", code);
      if (context.requestId) scope.setTag("request_id", context.requestId);
      // The sanitizer replaces every exception value with a fixed string, so
      // group by failure mode explicitly instead of by scrubbed message.
      if (rejected) {
        // Group by the rejected field, with indexes collapsed, since the
        // sanitizer scrubs the message.
        const param = (error.param ?? "body").replace(/\d+/g, "N");
        scope.setLevel("warning");
        scope.setTag("param", param);
        scope.setFingerprint([SERVICE, String(context.status), code, param]);
      } else {
        scope.setFingerprint([SERVICE, String(context.status), code]);
      }
      scope.setContext("routing_request", {
        method: context.request.method,
        route: sanitizedRequestRoute(context.request.url),
        router_id: context.routerId,
        request_id: context.requestId ?? null,
        source_protocol: context.sourceProtocol,
        status: context.status,
      });
      sdk.captureException(error);
    });
  } catch (captureError) {
    warnCaptureFailure(captureError);
  }
}

function isGatewayValidationError(error: unknown): error is HttpError {
  return error instanceof HttpError
    && error.status === 400
    && error.code === "invalid_request_error";
}

/**
 * Report failures deliberately caught outside the ingress exception path,
 * including work after a response has started and process shutdown. Leaving
 * these as logs would make durable-work loss invisible to the existing
 * Sentry-to-Slack alerts.
 */
export function captureOperationalError(
  error: unknown,
  context: OperationalErrorContext,
): void {
  const sdk = activeSdk;
  if (sdk === null) return;

  try {
    sdk.withScope((scope) => {
      scope.setTag("service", SERVICE);
      scope.setTag("error_code", context.code);
      if (context.requestId) scope.setTag("request_id", context.requestId);
      if (context.routerId) scope.setTag("router_id", context.routerId);
      scope.setFingerprint([SERVICE, "operational", context.code]);
      sdk.captureException(error);
    });
  } catch (captureError) {
    warnCaptureFailure(captureError);
  }
}

export function sanitizeSentryEvent(event: ErrorEvent): ErrorEvent {
  const tags = Object.fromEntries(
    Object.entries(event.tags ?? {}).filter(([key]) => SAFE_TAGS.has(key)),
  );
  const routingContext = sanitizeRoutingContext(
    event.contexts?.routing_request,
  );
  const request = event.request
    ? {
        method: event.request.method,
        url: sanitizedRequestRoute(event.request.url),
      }
    : undefined;

  return {
    type: undefined,
    event_id: event.event_id,
    timestamp: event.timestamp,
    platform: event.platform,
    level: event.level,
    environment: event.environment,
    release: event.release,
    sdk: event.sdk,
    modules: event.modules,
    fingerprint: event.fingerprint,
    tags: Object.keys(tags).length > 0 ? tags : undefined,
    contexts: routingContext
      ? { routing_request: routingContext }
      : undefined,
    request,
    exception: event.exception
      ? {
          values: event.exception.values?.map(sanitizeException),
        }
      : undefined,
    message: event.message ? "Router runtime error" : undefined,
    logentry: event.logentry
      ? { message: "Router runtime error" }
      : undefined,
  };
}

export function sanitizedRequestRoute(
  url: string | null | undefined,
): string {
  if (!url) return "/unmatched";
  let pathname: string;
  try {
    pathname = new URL(url, "http://routing.invalid").pathname;
  } catch {
    return "/unmatched";
  }
  if (pathname === "/health" || pathname === "/healthz") return pathname;
  if (
    /^\/v1\/(chat\/completions|responses|messages|models)$/.test(pathname)
  ) {
    return pathname;
  }
  const routed = pathname.match(
    /^\/[^/]+(\/v1)?\/(chat\/completions|responses|messages|models)$/,
  );
  if (!routed) return "/unmatched";
  return `/:router_id${routed[1] ?? ""}/${routed[2]}`;
}

export async function shutdownSentry(): Promise<void> {
  const sdk = activeSdk;
  activeSdk = null;
  if (sdk === null) return;
  try {
    await sdk.close(SENTRY_CLOSE_TIMEOUT_MS);
  } catch (error) {
    console.warn(
      "telemetry.sentry_shutdown_failed",
      error instanceof Error ? error.name : "UnknownError",
    );
  }
}

function sanitizeException(exception: Exception): Exception {
  return {
    // Error.name is mutable and third-party/provider errors can populate it.
    // Keep the explicit fingerprint for grouping and never forward that value.
    type: "RouterRuntimeError",
    value: "Router runtime error",
    stacktrace: exception.stacktrace
      ? {
          frames: exception.stacktrace.frames?.map(sanitizeStackFrame),
        }
      : undefined,
    mechanism: exception.mechanism
      ? {
          type: exception.mechanism.type,
          handled: exception.mechanism.handled,
        }
      : undefined,
  };
}

function sanitizeStackFrame(frame: StackFrame): StackFrame {
  return {
    filename: frame.filename,
    function: frame.function,
    module: frame.module,
    lineno: frame.lineno,
    colno: frame.colno,
    abs_path: frame.abs_path,
    in_app: frame.in_app,
    instruction_addr: frame.instruction_addr,
    platform: frame.platform,
  };
}

function sanitizeRoutingContext(
  value: unknown,
): Record<string, string | number | null> | null {
  if (!isRecord(value)) return null;
  return {
    method: safeString(value.method),
    route: sanitizedRequestRoute(safeString(value.route)),
    router_id: safeString(value.router_id),
    request_id: safeString(value.request_id),
    source_protocol: safeString(value.source_protocol),
    status: safeNumber(value.status),
  };
}

function safeString(value: unknown): string | null {
  return typeof value === "string" ? value.slice(0, 200) : null;
}

function safeNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function warnCaptureFailure(error: unknown): void {
  console.warn(
    "telemetry.sentry_capture_failed",
    error instanceof Error ? error.name : "UnknownError",
  );
}
