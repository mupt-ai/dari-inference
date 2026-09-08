import { isRecord } from "@mupt-ai/dari-router/policy-engine";

const METADATA_TOKEN_TIMEOUT_MS = 300;
const TOKEN_EXPIRY_MARGIN_MS = 60_000;

type CachedToken = {
  value: string;
  expiresAtMs: number;
};

let cachedToken: CachedToken | null = null;
let pendingToken: Promise<string> | null = null;

/**
 * Return the Cloud Run service account's OAuth token without a static key or
 * Google SDK. The metadata endpoint is local to the instance; cache the token
 * until shortly before expiry so finalization remains one network hop in
 * the normal case.
 */
export function googleMetadataAccessToken(): Promise<string> {
  const now = Date.now();
  if (cachedToken !== null && cachedToken.expiresAtMs > now) {
    return Promise.resolve(cachedToken.value);
  }
  if (pendingToken !== null) return pendingToken;

  const request = fetchGoogleMetadataAccessToken(now);
  pendingToken = request;
  const clearPending = () => {
    if (pendingToken === request) pendingToken = null;
  };
  void request.then(clearPending, clearPending);
  return request;
}

async function fetchGoogleMetadataAccessToken(now: number): Promise<string> {
  const host = process.env.GCE_METADATA_HOST?.trim() || "metadata.google.internal";
  const baseUrl = /^https?:\/\//i.test(host) ? host : `http://${host}`;
  const signal = AbortSignal.timeout(METADATA_TOKEN_TIMEOUT_MS);
  const response = await fetch(
    `${baseUrl.replace(/\/$/, "")}/computeMetadata/v1/instance/service-accounts/default/token`,
    {
      headers: { "Metadata-Flavor": "Google" },
      signal,
    },
  );
  if (!response.ok) {
    throw new Error(`Google metadata token request failed with HTTP ${response.status}.`);
  }
  const payload: unknown = await response.json();
  if (
    !isRecord(payload) ||
    typeof payload.access_token !== "string" ||
    payload.access_token.length === 0 ||
    typeof payload.expires_in !== "number" ||
    !Number.isFinite(payload.expires_in) ||
    payload.expires_in <= 0
  ) {
    throw new Error("Google metadata token response was invalid.");
  }
  cachedToken = {
    value: payload.access_token,
    expiresAtMs:
      now + Math.max(0, payload.expires_in * 1_000 - TOKEN_EXPIRY_MARGIN_MS),
  };
  return cachedToken.value;
}

export function clearGoogleMetadataTokenCache(): void {
  cachedToken = null;
  pendingToken = null;
}
