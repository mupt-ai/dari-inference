import { bearerToken } from "@mupt-ai/dari-gateway/http/auth";
import { errorResponse, HttpError } from "@mupt-ai/dari-gateway/http/errors";
import { internalBackendFetch } from "../platform/internal_backend";
import { parseJsonRequest } from "@mupt-ai/dari-gateway/ingress/json";

const REQUEST_ID = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;

function isRequestId(value: unknown): value is string {
  return typeof value === "string" && REQUEST_ID.test(value);
}

/** Read-only metadata; never resolves a provider credential or executes inference. */
export async function handleRequestCosts(request: Request): Promise<Response> {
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
    const response = await internalBackendFetch("/internal/routing/request-costs", {
      api_key: apiKey,
      request_ids: ids,
    });
    if (!response.ok) {
      throw new HttpError(
        response.status === 401 ? 401 : 503,
        "Request pricing is unavailable.",
        "request_costs_unavailable",
      );
    }
    return new Response(await response.text(), {
      headers: { "Content-Type": "application/json", "Cache-Control": "no-store" },
    });
  } catch (error) {
    return errorResponse(error);
  }
}
