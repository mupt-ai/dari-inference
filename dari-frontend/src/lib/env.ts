const raw = import.meta.env.VITE_API_URL;
const posthogKeyRaw = import.meta.env.VITE_POSTHOG_KEY;
const posthogHostRaw = import.meta.env.VITE_POSTHOG_HOST;
const routingRaw = import.meta.env.VITE_ROUTING_URL;

export const API_URL = typeof raw === "string" ? raw.replace(/\/+$/, "") : "";
export const ROUTING_URL =
  typeof routingRaw === "string" ? routingRaw.trim().replace(/\/+$/, "") : "";
export const POSTHOG_KEY =
  typeof posthogKeyRaw === "string" ? posthogKeyRaw.trim() : "";
export const POSTHOG_HOST =
  typeof posthogHostRaw === "string" && posthogHostRaw.trim()
    ? posthogHostRaw.trim().replace(/\/+$/, "")
    : "https://us.i.posthog.com";
