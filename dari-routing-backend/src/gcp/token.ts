const METADATA_TOKEN_URL =
  "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token";
const REFRESH_BEFORE_EXPIRY_MS = 60_000;

let cached: { token: string; expiresAt: number } | null = null;
let pending: Promise<string> | null = null;

/** The service account's OAuth access token from the GCE metadata server, cached until a minute before it expires. */
export async function gcpAccessToken(): Promise<string> {
  if (cached && Date.now() < cached.expiresAt - REFRESH_BEFORE_EXPIRY_MS) return cached.token;
  pending ??= fetchToken().finally(() => {
    pending = null;
  });
  return await pending;
}

async function fetchToken(): Promise<string> {
  const response = await fetch(METADATA_TOKEN_URL, { headers: { "Metadata-Flavor": "Google" } });
  if (!response.ok) throw new Error(`The metadata server answered ${response.status} for an access token.`);
  const body = (await response.json()) as { access_token?: unknown; expires_in?: unknown };
  if (typeof body.access_token !== "string" || typeof body.expires_in !== "number") {
    throw new Error("The metadata server answered without an access token.");
  }
  cached = { token: body.access_token, expiresAt: Date.now() + body.expires_in * 1000 };
  return body.access_token;
}

/** Test-only: forget the cached token. */
export function resetGcpAccessTokenForTests(): void {
  cached = null;
  pending = null;
}
