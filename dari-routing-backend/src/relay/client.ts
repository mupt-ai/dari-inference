import { HttpError } from "@mupt-ai/dari-gateway/http/errors";
import { DEVICE_PLAN_KINDS, isDevicePlanKind, type DevicePlanKind } from "@mupt-ai/dari-gateway/models/subscriptions";

import { INTERNAL_DEVICES_PREFIX } from "./relay";

type Env = Record<string, string | undefined>;

/** Where the routing service reaches the Link relay, and the secret it proves itself with. */
export type LinkRelay = { url: string; secret: string };

/** The relay from `DARI_LINK_RELAY_URL` and `DARI_LINK_RELAY_SECRET`; throws 503 when either is unset. */
export function linkRelay(env: Env = process.env): LinkRelay {
  const url = env.DARI_LINK_RELAY_URL?.trim().replace(/\/+$/, "");
  const secret = env.DARI_LINK_RELAY_SECRET?.trim();
  if (!url || !secret) throw new HttpError(503, "Dari Link devices are not configured on this deployment.", "link_not_configured");
  return { url, secret };
}

/** The relay address computers connect to: `DARI_LINK_RELAY_PUBLIC_URL`, else the one the service uses. */
export function publicRelayUrl(env: Env = process.env): string {
  return env.DARI_LINK_RELAY_PUBLIC_URL?.trim().replace(/\/+$/, "") || linkRelay(env).url;
}

/**
 * The kinds of plan Link serves from users' computers: `DARI_LINK_DEVICE_KINDS`
 * (a comma list) when set, every device kind otherwise. The kill switch for a
 * kind whose provider stops allowing it.
 */
export function linkDeviceKinds(env: Env = process.env): DevicePlanKind[] {
  const configured = env.DARI_LINK_DEVICE_KINDS;
  if (configured === undefined) return [...DEVICE_PLAN_KINDS];
  const kinds = configured.split(",").map((kind) => kind.trim()).filter((kind) => kind !== "");
  const unknown = kinds.filter((kind) => !isDevicePlanKind(kind));
  if (unknown.length > 0) throw new Error(`DARI_LINK_DEVICE_KINDS names unknown device kinds: ${unknown.join(", ")}.`);
  return kinds as DevicePlanKind[];
}

/** The base URL that tunnels to one computer's local gateway. */
export function deviceBaseUrl(relay: LinkRelay, deviceId: string): string {
  return `${relay.url}${INTERNAL_DEVICES_PREFIX}${encodeURIComponent(deviceId)}`;
}

/** Call a computer's local gateway through the relay. A 503 means the computer is offline. */
export async function callDevice(
  relay: LinkRelay,
  fetch: (url: string, init: RequestInit) => Promise<Response>,
  deviceId: string,
  method: string,
  path: string,
  body?: unknown,
): Promise<Response> {
  return await fetch(`${deviceBaseUrl(relay, deviceId)}${path}`, {
    method,
    headers: {
      Authorization: `Bearer ${relay.secret}`,
      ...(body === undefined ? {} : { "Content-Type": "application/json" }),
    },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
}
