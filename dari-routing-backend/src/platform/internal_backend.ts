import { HttpError } from "../http/errors";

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
  return await fetch(`${baseUrl.replace(/\/$/, "")}${path}`, {
    method: "POST",
    headers: {
      "Accept": "application/json",
      "Content-Type": "application/json",
      "X-Dari-Internal-Token": internalToken,
    },
    body: typeof body === "string" ? body : JSON.stringify(body),
  });
}
