import { timingSafeEqual } from "node:crypto";

import { HttpError } from "@mupt-ai/dari-gateway/http/errors";

/** Refuse a caller of an internal route that lacks the shared internal token. */
export function requireInternalToken(request: Request): void {
  const expected = process.env.DARI_ROUTING_INTERNAL_TOKEN;
  if (!expected) throw new HttpError(500, "DARI_ROUTING_INTERNAL_TOKEN is not configured.", "configuration_error");
  const a = Buffer.from(expected);
  const b = Buffer.from(request.headers.get("x-dari-internal-token") ?? "");
  if (a.length !== b.length || !timingSafeEqual(a, b)) {
    throw new HttpError(401, "Missing or invalid internal token.", "authentication_error");
  }
}
