type Env = Record<string, string | undefined>;

/** A Supabase access token's subject, the user's `supabase_user_id`. */
export type SupabaseJwtVerifier = (token: string) => Promise<string>;

/** Why a token was refused; callers answer it as an invalid session. */
export class InvalidSupabaseToken extends Error {}

type Jwk = JsonWebKey & { kid?: string; alg?: string };
type Algorithm = { name: string; hash?: string; namedCurve?: string };

// The algorithms the control plane accepts (`app/auth.py`), as WebCrypto names them.
const ALGORITHMS: Record<string, { importAs: Algorithm; verifyAs: Algorithm }> = {
  RS256: {
    importAs: { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" },
    verifyAs: { name: "RSASSA-PKCS1-v1_5" },
  },
  ES256: {
    importAs: { name: "ECDSA", namedCurve: "P-256" },
    verifyAs: { name: "ECDSA", hash: "SHA-256" },
  },
  EdDSA: { importAs: { name: "Ed25519" }, verifyAs: { name: "Ed25519" } },
};
// PyJWKClient's default: the key set is fetched again after five minutes,
// or sooner when a token names a key it does not have.
const JWKS_LIFESPAN_MS = 300_000;
const DISCOVERY_TIMEOUT_MS = 10_000;
// A token naming an unknown key refetches the set at most this often, so
// forged key IDs cannot make every request call Supabase.
const JWKS_MIN_REFETCH_MS = 30_000;

/**
 * Port of the control plane's `SupabaseJwtVerifier`: the token is signed by
 * a key in the project's JWKS, issued by the issuer its OIDC discovery names
 * (learned on first use; custom domains do not rewrite `iss`), unexpired,
 * and carries `sub` and an `email` or `phone`. The audience is not checked.
 */
export function supabaseJwtVerifier(env: Env = process.env): SupabaseJwtVerifier {
  const base = env.SUPABASE_URL?.trim().replace(/\/+$/, "");
  if (!base) throw new Error("SUPABASE_URL is not configured.");
  const authUrl = `${base}/auth/v1`;
  let issuer: string | undefined;
  let keys: { fetchedAt: number; byKid: Map<string, Jwk> } | undefined;

  const fetchJson = async (url: string) => {
    const response = await fetch(url, { signal: AbortSignal.timeout(DISCOVERY_TIMEOUT_MS) });
    if (!response.ok) throw new Error(`${url} answered ${response.status}.`);
    return (await response.json()) as Record<string, unknown>;
  };
  const signingKey = async (kid: string | undefined): Promise<Jwk> => {
    const fresh = keys !== undefined && Date.now() - keys.fetchedAt < JWKS_LIFESPAN_MS;
    const unknownKid = kid !== undefined && keys !== undefined && !keys.byKid.has(kid)
      && Date.now() - keys.fetchedAt >= JWKS_MIN_REFETCH_MS;
    if (!fresh || unknownKid) {
      const body = await fetchJson(`${authUrl}/.well-known/jwks.json`);
      const list = (Array.isArray(body.keys) ? body.keys : []) as Jwk[];
      keys = { fetchedAt: Date.now(), byKid: new Map(list.map((key) => [key.kid ?? "", key])) };
    }
    // As PyJWKClient: a token without a kid uses the set's only key.
    const key = kid === undefined && keys!.byKid.size === 1 ? [...keys!.byKid.values()][0] : keys!.byKid.get(kid ?? "");
    if (key === undefined) throw new InvalidSupabaseToken("Unable to find a signing key that matches the token.");
    return key;
  };

  return async (token) => {
    if (issuer === undefined) {
      const metadata = await fetchJson(`${authUrl}/.well-known/openid-configuration`);
      if (typeof metadata.issuer !== "string" || !metadata.issuer) {
        throw new Error(`Supabase OIDC discovery at ${authUrl} returned no issuer.`);
      }
      issuer = metadata.issuer;
    }
    const parts = token.split(".");
    if (parts.length !== 3) throw new InvalidSupabaseToken("Not a JWT.");
    const [headerPart, payloadPart, signaturePart] = parts as [string, string, string];
    const header = decodeJson(headerPart);
    const algorithm = ALGORITHMS[String(header.alg)];
    if (algorithm === undefined) throw new InvalidSupabaseToken("The token's algorithm is not allowed.");
    const jwk = await signingKey(typeof header.kid === "string" ? header.kid : undefined);
    const { kid: _kid, alg: _alg, ...material } = jwk;
    let verified: boolean;
    try {
      const key = await crypto.subtle.importKey("jwk", material, algorithm.importAs, false, ["verify"]);
      verified = await crypto.subtle.verify(
        algorithm.verifyAs,
        key,
        base64url(signaturePart),
        new TextEncoder().encode(`${headerPart}.${payloadPart}`),
      );
    } catch {
      verified = false;
    }
    if (!verified) throw new InvalidSupabaseToken("Signature verification failed.");

    const claims = decodeJson(payloadPart);
    const now = Date.now() / 1000;
    if (claims.exp !== undefined && !(typeof claims.exp === "number" && now < claims.exp)) {
      throw new InvalidSupabaseToken("The token has expired.");
    }
    if (claims.nbf !== undefined && !(typeof claims.nbf === "number" && claims.nbf <= now)) {
      throw new InvalidSupabaseToken("The token is not yet valid.");
    }
    if (claims.iat !== undefined && !(typeof claims.iat === "number" && claims.iat <= now)) {
      throw new InvalidSupabaseToken("The token was issued in the future.");
    }
    if (claims.iss !== issuer) throw new InvalidSupabaseToken("Invalid issuer.");
    if (typeof claims.sub !== "string" || !claims.sub) throw new InvalidSupabaseToken("Supabase access token is missing `sub`.");
    const present = (claim: unknown) => typeof claim === "string" && claim !== "";
    if (!present(claims.email) && !present(claims.phone)) {
      throw new InvalidSupabaseToken("Supabase access token has neither `email` nor `phone`.");
    }
    return claims.sub;
  };
}

function base64url(text: string): Uint8Array<ArrayBuffer> {
  return new Uint8Array(Buffer.from(text, "base64url"));
}

function decodeJson(part: string): Record<string, unknown> {
  try {
    const value: unknown = JSON.parse(new TextDecoder().decode(base64url(part)));
    if (typeof value === "object" && value !== null && !Array.isArray(value)) return value as Record<string, unknown>;
  } catch {
    // Reported below.
  }
  throw new InvalidSupabaseToken("The token is not valid JSON.");
}
