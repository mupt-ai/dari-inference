import { HttpError } from "@mupt-ai/dari-gateway/http/errors";

export const INTERNAL_BACKEND_TIMEOUT_MS = 5_000;

/**
 * POST a JSON payload to the Dari control plane's internal API. String
 * bodies are sent as-is for callers that pre-serialize (size-bounded
 * reports); everything else is JSON-stringified.
 */
export async function internalBackendFetch(path: string, body: unknown): Promise<Response> {
  const baseUrl = process.env.DARI_BACKEND_INTERNAL_URL;
  const internalToken = process.env.DARI_ROUTING_INTERNAL_TOKEN;
  if (!baseUrl) throw new HttpError(500, "DARI_BACKEND_INTERNAL_URL is not configured.", "configuration_error");
  if (!internalToken) throw new HttpError(500, "DARI_ROUTING_INTERNAL_TOKEN is not configured.", "configuration_error");
  const timeoutSignal = AbortSignal.timeout(INTERNAL_BACKEND_TIMEOUT_MS);
  try {
    const response = await fetch(`${baseUrl.replace(/\/$/, "")}${path}`, {
      method: "POST",
      headers: {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "X-Dari-Internal-Token": internalToken,
      },
      body: typeof body === "string" ? body : JSON.stringify(body),
      signal: timeoutSignal,
    });
    // All internal endpoints return small JSON acknowledgements. Buffer before
    // returning so the same deadline covers both headers and a stalled body;
    // otherwise body parsing would happen outside this timeout classifier.
    const responseBody =
      response.body === null ? null : await response.arrayBuffer();
    return new Response(responseBody, {
      status: response.status,
      statusText: response.statusText,
      headers: response.headers,
    });
  } catch (error) {
    // Once the deadline has fired, whatever rejected did so because of it: a
    // stalled body read surfaces a different AbortError or TypeError than the
    // signal's own reason, so classify on the signal state, not the object.
    if (timeoutSignal.aborted) {
      throw new HttpError(
        503,
        "Dari internal backend request timed out.",
        "internal_backend_timeout",
      );
    }
    throw error;
  }
}
