import { bearerToken } from "@mupt-ai/dari-gateway/http/auth";
import { errorResponse, HttpError } from "@mupt-ai/dari-gateway/http/errors";
import { parseJsonRequest } from "@mupt-ai/dari-gateway/ingress/json";
import { isRecord } from "@mupt-ai/dari-router/policy-engine";

import { authenticateApiKey } from "../auth/api_keys";
import type { RoutingDb } from "../db/client";
import { publicRelayUrl } from "../relay/client";
import { deviceForToken, DEVICE_TOKEN_PREFIX, redeemPairing, revokeDevice } from "../store/link_devices";

/**
 * The calls a user's computer makes to pair with Dari Link: redeem the code
 * the Link pages showed for a device token, give it back, and, for a gateway
 * signed in with its user's Dari key, find the relay.
 */

type Env = Record<string, string | undefined>;

const MAX_TEXT = 128;
const JSON_HEADERS = { "Content-Type": "application/json", "Cache-Control": "no-store" };

function field(body: Record<string, unknown>, name: string, required: boolean): string | null {
  const value = body[name];
  if (value === undefined || value === null) {
    if (required) throw new HttpError(400, `${name} is required.`, "invalid_request");
    return null;
  }
  if (typeof value !== "string" || !value.trim() || value.length > MAX_TEXT) {
    throw new HttpError(400, `${name} must be a non-empty string of at most ${MAX_TEXT} characters.`, "invalid_request");
  }
  return value.trim();
}

/** `POST /v1/link/devices/pair` `{code, gateway_id, name, platform, version}`: the computer's device token. */
export async function handleDevicePair(request: Request, db: () => RoutingDb, env: Env = process.env): Promise<Response> {
  try {
    const body = await parseJsonRequest(request);
    if (!isRecord(body)) throw new HttpError(400, "The body must be a JSON object.", "invalid_request");
    const code = field(body, "code", true)!;
    const device = {
      id: field(body, "gateway_id", true)!,
      name: field(body, "name", false) ?? "Computer",
      platform: field(body, "platform", false),
      version: field(body, "version", false),
    };
    const relayUrl = publicRelayUrl(env);
    const paired = await db().run((sql) => redeemPairing(sql, code, device));
    return new Response(JSON.stringify({
      device_token: paired.token,
      user: paired.email === null ? {} : { email: paired.email },
      relay_url: relayUrl,
    }), { status: 200, headers: JSON_HEADERS });
  } catch (error) {
    return errorResponse(error);
  }
}

/** `POST /v1/link/devices/unpair` with the device token: this computer stops serving Link. */
export async function handleDeviceUnpair(request: Request, db: () => RoutingDb): Promise<Response> {
  try {
    const token = bearerToken(request.headers);
    if (!token.startsWith(DEVICE_TOKEN_PREFIX)) throw new HttpError(401, "Missing or invalid device token.", "authentication_error");
    await db().run(async (sql) => {
      const device = await deviceForToken(sql, token);
      if (device === null) throw new HttpError(401, "This computer is not paired.", "authentication_error");
      await revokeDevice(sql, device.userId, device.id);
    });
    return new Response(JSON.stringify({ unpaired: true }), { status: 200, headers: JSON_HEADERS });
  } catch (error) {
    return errorResponse(error);
  }
}

/** `GET /v1/link/devices/relay` with a Dari key: where a signed-in gateway connects to serve Link. */
export async function handleDeviceRelay(request: Request, db: () => RoutingDb, env: Env = process.env): Promise<Response> {
  try {
    const apiKey = bearerToken(request.headers);
    const auth = await db().run((sql) => authenticateApiKey(sql, apiKey, { requiredKeyType: null }));
    if (auth === null) throw new HttpError(401, "Missing or invalid API key.", "authentication_error");
    if (auth.credentialUserId === null) {
      throw new HttpError(403, "This API key acts for no user; sign in with `dari auth login`.", "permission_denied");
    }
    return new Response(JSON.stringify({ relay_url: publicRelayUrl(env) }), { status: 200, headers: JSON_HEADERS });
  } catch (error) {
    return errorResponse(error);
  }
}
