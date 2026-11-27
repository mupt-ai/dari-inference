import { errorResponse } from "@mupt-ai/dari-gateway/http/errors";
import { parseJsonRequest } from "@mupt-ai/dari-gateway/ingress/json";
import { linkAppMetadata } from "@mupt-ai/dari-gateway/link/endpoints";
import { newLinkApp, newLinkClientSecret } from "@mupt-ai/dari-gateway/link/service";
import { hostedLink } from "../platform/hosted_link";
import { requireInternalToken } from "./internal_token";

/**
 * The control plane's developer console registers Dari Link apps, changes
 * their names and redirect URIs, and rotates their secrets here, then stores
 * what it gets: every app is checked and made
 * by the gateway, as its own registration does. Callers authenticate with the
 * shared internal token. A secret is returned this once, beside its hash.
 */
export async function handleLinkAppNew(request: Request): Promise<Response> {
  try {
    requireInternalToken(request);
    const { record, clientSecret } = newLinkApp(linkAppMetadata(hostedLink, await parseJsonRequest(request)));
    return Response.json({
      client_id: record.clientId,
      name: record.name,
      redirect_uris: record.redirectUris,
      client_secret: clientSecret ?? null,
      client_secret_hash: record.clientSecretHash,
    }, { headers: { "Cache-Control": "no-store" } });
  } catch (error) {
    return errorResponse(error);
  }
}

/** An app's new name and redirect URIs, checked as registration checks them. */
export async function handleLinkAppCheck(request: Request): Promise<Response> {
  try {
    requireInternalToken(request);
    const { name, redirectUris } = linkAppMetadata(hostedLink, await parseJsonRequest(request));
    return Response.json({ name, redirect_uris: redirectUris });
  } catch (error) {
    return errorResponse(error);
  }
}

export async function handleLinkClientSecretNew(request: Request): Promise<Response> {
  try {
    requireInternalToken(request);
    const { secret, hash } = newLinkClientSecret();
    return Response.json({ client_secret: secret, client_secret_hash: hash }, { headers: { "Cache-Control": "no-store" } });
  } catch (error) {
    return errorResponse(error);
  }
}
