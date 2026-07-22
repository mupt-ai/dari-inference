import { createHmac, timingSafeEqual } from "node:crypto";

import { HttpError } from "./errors";

export function bearerToken(headers: Headers): string {
  const value = headers.get("authorization") ?? "";
  const [scheme, token] = value.split(/\s+/, 2);
  if (scheme?.toLowerCase() !== "bearer" || !token) {
    throw new HttpError(401, "Missing or invalid routing API key.", "authentication_error");
  }
  return token;
}

export function anthropicToken(headers: Headers): string {
  const authorization = headers.get("authorization");
  if (authorization) return bearerToken(headers);
  const apiKey = headers.get("x-api-key");
  if (!apiKey) {
    throw new HttpError(401, "Missing or invalid routing API key.", "authentication_error");
  }
  return apiKey;
}

export function resolveArgs(args: { routerId: string; apiKey: string }): {
  routerId: string;
  apiKey?: string;
  organizationId?: string;
  userId?: string;
} {
  const internalToken = process.env.DARI_ROUTING_INTERNAL_TOKEN;
  const runtimeToken = internalToken ? verifyRuntimeRoutingToken(args.apiKey, internalToken, args.routerId) : null;
  if (runtimeToken) {
    return {
      routerId: args.routerId,
      organizationId: runtimeToken.organizationId,
      ...(runtimeToken.userId ? { userId: runtimeToken.userId } : {}),
    };
  }
  if (internalToken && constantTimeEquals(args.apiKey, internalToken)) {
    throw new HttpError(401, "Agent routing requires a scoped runtime token.", "authentication_error");
  }
  return { routerId: args.routerId, apiKey: args.apiKey };
}

function verifyRuntimeRoutingToken(
  token: string,
  secret: string,
  routerId: string,
): { organizationId: string; userId?: string } | null {
  const prefix = "dari_runtime_";
  if (!token.startsWith(prefix)) return null;
  const body = token.slice(prefix.length);
  const separator = body.lastIndexOf(".");
  if (separator <= 0) return null;
  const payloadText = body.slice(0, separator);
  const signature = body.slice(separator + 1);
  const expected = base64url(createHmac("sha256", secret).update(payloadText).digest());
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
  if (data.user_id !== undefined && (typeof data.user_id !== "string" || !data.user_id.trim())) return null;
  if (typeof data.exp !== "number" || data.exp < Math.floor(Date.now() / 1000)) return null;
  return {
    organizationId: data.organization_id.trim(),
    ...(typeof data.user_id === "string" ? { userId: data.user_id.trim() } : {}),
  };
}

function base64url(bytes: Buffer): string {
  return bytes.toString("base64url");
}

function constantTimeEquals(candidate: string, expected: string): boolean {
  const candidateBytes = Buffer.from(candidate);
  const expectedBytes = Buffer.from(expected);
  return candidateBytes.length === expectedBytes.length && timingSafeEqual(candidateBytes, expectedBytes);
}
