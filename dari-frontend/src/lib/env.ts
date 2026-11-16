const raw = import.meta.env.VITE_API_URL;
const posthogKeyRaw = import.meta.env.VITE_POSTHOG_KEY;
const posthogHostRaw = import.meta.env.VITE_POSTHOG_HOST;
const routingRaw = import.meta.env.VITE_ROUTING_URL;
const appRaw = import.meta.env.VITE_APP_URL;

export const LOCAL_ROUTING_PATH = "/_routing";

export function resolveRoutingUrl(
  configuredUrl: unknown,
  browserOrigin?: string,
): string {
  if (typeof configuredUrl === "string" && configuredUrl.trim()) {
    return configuredUrl.trim().replace(/\/+$/, "");
  }
  const origin = browserOrigin?.trim().replace(/\/+$/, "");
  return origin ? `${origin}${LOCAL_ROUTING_PATH}` : LOCAL_ROUTING_PATH;
}

export const API_URL = typeof raw === "string" ? raw.replace(/\/+$/, "") : "";
export const ROUTING_URL = resolveRoutingUrl(
  routingRaw,
  typeof window === "undefined" ? undefined : window.location.origin,
);
// The main Dari app, for the console's link to it; empty when not configured.
export const APP_URL =
  typeof appRaw === "string" ? appRaw.trim().replace(/\/+$/, "") : "";
export const POSTHOG_KEY =
  typeof posthogKeyRaw === "string" ? posthogKeyRaw.trim() : "";
export const POSTHOG_HOST =
  typeof posthogHostRaw === "string" && posthogHostRaw.trim()
    ? posthogHostRaw.trim().replace(/\/+$/, "")
    : "https://us.i.posthog.com";
