import { HttpError } from "@mupt-ai/dari-gateway/http/errors";

export const INTERNAL_BACKEND_TIMEOUT_MS = 5_000;

export interface InternalBackendFetchOptions {
  /**
   * Attempts before giving up. Each attempt gets its own deadline, so the
   * worst case is attempts x INTERNAL_BACKEND_TIMEOUT_MS. Only a timed-out
   * or failed transport is retried; any HTTP response, including 5xx, is
   * returned as-is. Ask for more than one only when the endpoint dedupes by
   * request id, because the abandoned attempt may still land on the API.
   */
  attempts?: number;
  /** Pause before a retry, for background reports that can afford to wait. */
  retryDelayMs?: number;
  /** Per-attempt deadline, for writes larger than a routing report. */
  timeoutMs?: number;
}

/**
 * POST a JSON payload to the Dari control plane's internal API. String
 * bodies are sent as-is for callers that pre-serialize (size-bounded
 * reports); everything else is JSON-stringified.
 */
export async function internalBackendFetch(
  path: string,
  body: unknown,
  options: InternalBackendFetchOptions = {},
): Promise<Response> {
  const baseUrl = process.env.DARI_BACKEND_INTERNAL_URL;
  const internalToken = process.env.DARI_ROUTING_INTERNAL_TOKEN;
  if (!baseUrl) throw new HttpError(500, "DARI_BACKEND_INTERNAL_URL is not configured.", "configuration_error");
  if (!internalToken) throw new HttpError(500, "DARI_ROUTING_INTERNAL_TOKEN is not configured.", "configuration_error");
  const url = `${baseUrl.replace(/\/$/, "")}${path}`;
  const serialized = typeof body === "string" ? body : JSON.stringify(body);
  const attempts = Math.max(1, Math.floor(options.attempts ?? 1));
  const retryDelayMs = Math.max(0, options.retryDelayMs ?? 0);
  for (let attempt = 1; ; attempt += 1) {
    try {
      return await fetchOnce(url, serialized, internalToken, options.timeoutMs ?? INTERNAL_BACKEND_TIMEOUT_MS);
    } catch (error) {
      if (attempt >= attempts || !isRetryableFailure(error)) throw error;
      if (retryDelayMs > 0) {
        await new Promise((resolve) => setTimeout(resolve, retryDelayMs));
      }
    }
  }
}

async function fetchOnce(url: string, body: string, internalToken: string, timeoutMs: number): Promise<Response> {
  const timeoutSignal = AbortSignal.timeout(timeoutMs);
  try {
    const response = await fetch(url, {
      method: "POST",
      headers: {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "X-Dari-Internal-Token": internalToken,
      },
      body,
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

/** A deadline or a transport failure; an HTTP response never throws here. */
function isRetryableFailure(error: unknown): boolean {
  if (error instanceof HttpError) return error.code === "internal_backend_timeout";
  return true;
}
