import { bearerToken } from "@mupt-ai/dari-gateway/http/auth";
import { errorResponse, HttpError } from "@mupt-ai/dari-gateway/http/errors";
import { parseJsonRequest } from "@mupt-ai/dari-gateway/ingress/json";
import { sharedRoutingDb, type RoutingDb } from "../db/client";
import { requestCosts, type RequestCosts } from "../store/request_costs";
import { codePointLength } from "../store/text";

const REQUEST_ID = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;

function isRequestId(value: unknown): value is string {
  return typeof value === "string" && REQUEST_ID.test(value);
}

// The longest key the control plane's pricing lookup accepted.
const API_KEY_MAX_CHARS = 4096;

/** Read-only metadata; never resolves a provider credential or executes inference. */
export async function handleRequestCosts(
  request: Request,
  db: () => RoutingDb = sharedRoutingDb,
): Promise<Response> {
  try {
    const apiKey = bearerToken(request.headers);
    const body = await parseJsonRequest(request);
    const ids = body.request_ids;
    if (!Array.isArray(ids) || ids.length < 1 || ids.length > 1000) {
      throw new HttpError(
        400,
        "request_ids must contain between 1 and 1000 UUIDs.",
        "invalid_request_error",
      );
    }
    if (!ids.every(isRequestId)) {
      throw new HttpError(
        400,
        "Every request_ids entry must be a UUID.",
        "invalid_request_error",
      );
    }
    if (new Set(ids).size !== ids.length) {
      throw new HttpError(
        400,
        "request_ids must not contain duplicates.",
        "invalid_request_error",
      );
    }
    let costs: RequestCosts | null;
    try {
      // Longer keys were refused by the control plane's lookup, and any
      // lookup failure is reported without detail.
      if (codePointLength(apiKey) > API_KEY_MAX_CHARS) throw new Error("API key exceeds the lookup's limit.");
      costs = await requestCosts(db(), apiKey, ids);
    } catch {
      throw new HttpError(503, "Request pricing is unavailable.", "request_costs_unavailable");
    }
    if (costs === null) {
      throw new HttpError(401, "Request pricing is unavailable.", "request_costs_unavailable");
    }
    return new Response(JSON.stringify(costs), {
      headers: { "Content-Type": "application/json", "Cache-Control": "no-store" },
    });
  } catch (error) {
    return errorResponse(error);
  }
}
