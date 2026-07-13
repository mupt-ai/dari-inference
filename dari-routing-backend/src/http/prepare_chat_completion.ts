import { createHmac, randomUUID, timingSafeEqual } from "node:crypto";

import {
  buildRoutingContext,
  derivePrefixContext,
  type RoutingContext,
} from "../context/routing_context";
import { resolveRouter } from "../strategies/routing";
import { RequestReporter } from "../telemetry/report";
import type { ChatCompletionRequest, ResolvedRouter } from "../types";
import { HttpError } from "./errors";

export type PreparedChatCompletion = {
  requestId: string;
  routerId: string;
  payload: ChatCompletionRequest;
  credentials: ResolvedRouter;
  billable: boolean;
  routing: RoutingContext;
  reporter: RequestReporter;
};

export async function prepareChatCompletion(args: {
  request: Request;
  routerId: string;
  receivedAt: Date;
  startedMs: number;
}): Promise<PreparedChatCompletion> {
  const apiKey = bearerToken(args.request.headers);
  const payload = await parseJson(args.request);
  const requestId = args.request.headers.get("x-request-id") ?? randomUUID();
  const prefix = derivePrefixContext(args.routerId, payload);
  const resolveRequest = resolveArgs({ routerId: args.routerId, apiKey });
  const credentials = await resolveRouter({
    ...resolveRequest,
    prefixHashes: prefix.chain,
  });
  // Agent-session traffic authenticates with a scoped runtime token and is
  // billed by the session worker; only direct API-key calls on a
  // Dari-managed provider key bill org credits here.
  const billable = resolveRequest.organizationId === undefined;
  const routing = await buildRoutingContext({ payload, credentials, prefix });
  const reporter = new RequestReporter({
    requestId,
    credentials,
    routerId: args.routerId,
    payload,
    blockDepth: routing.blockDepth,
    zdr: routing.zdr,
    strategy: routing.strategy,
    receivedAt: args.receivedAt,
    startedMs: args.startedMs,
    conversationId: routing.conversationId,
    hits: routing.hits,
    evals: credentials.evals ?? [],
    costEstimates: routing.reportingCostEstimates,
    pruning: routing.pruning,
    previousDecision: routing.previousDecision,
    pricing: routing.pricing,
    chain: prefix.chain,
    fingerprints: prefix.fingerprints,
    reasoningEffortByModel: routing.reasoningEffortByModel,
  });

  return {
    requestId,
    routerId: args.routerId,
    payload,
    credentials,
    billable,
    routing,
    reporter,
  };
}

function resolveArgs(args: { routerId: string; apiKey: string }): {
  routerId: string;
  apiKey?: string;
  organizationId?: string;
} {
  const internalToken = process.env.DARI_ROUTING_INTERNAL_TOKEN;
  const runtimeToken = internalToken
    ? verifyRuntimeRoutingToken(args.apiKey, internalToken, args.routerId)
    : null;
  if (runtimeToken) {
    return { routerId: args.routerId, organizationId: runtimeToken.organizationId };
  }
  if (internalToken && constantTimeEquals(args.apiKey, internalToken)) {
    throw new HttpError(
      401,
      "Agent routing requires a scoped runtime token.",
      "authentication_error",
    );
  }
  return { routerId: args.routerId, apiKey: args.apiKey };
}

function verifyRuntimeRoutingToken(
  token: string,
  secret: string,
  routerId: string,
): { organizationId: string } | null {
  const prefix = "dari_runtime_";
  if (!token.startsWith(prefix)) return null;
  const body = token.slice(prefix.length);
  const separator = body.lastIndexOf(".");
  if (separator <= 0) return null;
  const payloadText = body.slice(0, separator);
  const signature = body.slice(separator + 1);
  const expected = createHmac("sha256", secret).update(payloadText).digest("base64url");
  if (!constantTimeEquals(signature, expected)) return null;
  let payload: unknown;
  try {
    payload = JSON.parse(Buffer.from(payloadText, "base64url").toString("utf8"));
  } catch {
    return null;
  }
  if (!payload || typeof payload !== "object") return null;
  const data = payload as Record<string, unknown>;
  if (data.router_id !== routerId) return null;
  if (typeof data.organization_id !== "string" || !data.organization_id.trim()) return null;
  if (typeof data.exp !== "number" || data.exp < Math.floor(Date.now() / 1000)) return null;
  return { organizationId: data.organization_id.trim() };
}

function constantTimeEquals(candidate: string, expected: string): boolean {
  const candidateBytes = Buffer.from(candidate);
  const expectedBytes = Buffer.from(expected);
  return (
    candidateBytes.length === expectedBytes.length &&
    timingSafeEqual(candidateBytes, expectedBytes)
  );
}

function bearerToken(headers: Headers): string {
  const value = headers.get("authorization") ?? "";
  const [scheme, token] = value.split(/\s+/, 2);
  if (scheme?.toLowerCase() !== "bearer" || !token) {
    throw new HttpError(
      401,
      "Missing or invalid routing API key.",
      "authentication_error",
    );
  }
  return token;
}

async function parseJson(request: Request): Promise<ChatCompletionRequest> {
  let payload: unknown;
  try {
    payload = await request.json();
  } catch {
    throw new HttpError(
      400,
      "Request body must be valid JSON.",
      "invalid_request_error",
    );
  }
  if (typeof payload !== "object" || payload === null || Array.isArray(payload)) {
    throw new HttpError(
      400,
      "Request body must be a JSON object.",
      "invalid_request_error",
    );
  }
  return payload as ChatCompletionRequest;
}
