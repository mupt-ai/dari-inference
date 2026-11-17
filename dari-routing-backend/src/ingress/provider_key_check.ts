import { errorResponse, HttpError } from "@mupt-ai/dari-gateway/http/errors";
import { parseJsonRequest } from "@mupt-ai/dari-gateway/ingress/json";
import { checkProviderKey } from "@mupt-ai/dari-gateway/providers/key_check";
import { requireInternalToken } from "./internal_token";

/**
 * The control plane asks here whether a provider accepts an API key before it
 * saves the key, so the gateway's provider checks are the only ones. Callers
 * authenticate with the shared internal token.
 */
export async function handleProviderKeyCheck(request: Request): Promise<Response> {
  try {
    requireInternalToken(request);
    const body = await parseJsonRequest(request);
    if (typeof body.provider !== "string" || !body.provider || typeof body.key !== "string" || !body.key) {
      throw new HttpError(400, "provider and key must be non-empty strings.", "invalid_request_error");
    }
    return Response.json(await checkProviderKey({ provider: body.provider, key: body.key, fetch }));
  } catch (error) {
    return errorResponse(error);
  }
}
