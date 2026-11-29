import { afterEach, expect, test } from "bun:test";

import { InvalidSupabaseToken, supabaseJwtVerifier } from "./supabase_jwt";

const originalFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = originalFetch;
});

const ISSUER = "https://project.supabase.co/auth/v1";

async function supabase(alg: "ES256" | "RS256" | "EdDSA") {
  const params =
    alg === "ES256"
      ? { name: "ECDSA", namedCurve: "P-256" }
      : alg === "RS256"
        ? { name: "RSASSA-PKCS1-v1_5", modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" }
        : { name: "Ed25519" };
  const pair = (await crypto.subtle.generateKey(params, true, ["sign", "verify"])) as CryptoKeyPair;
  const jwk = { ...(await crypto.subtle.exportKey("jwk", pair.publicKey)), kid: "k1" };
  const asked: string[] = [];
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    const url = String(input);
    asked.push(url);
    if (url === "https://auth.dari.test/auth/v1/.well-known/openid-configuration") return Response.json({ issuer: ISSUER });
    if (url === "https://auth.dari.test/auth/v1/.well-known/jwks.json") return Response.json({ keys: [jwk] });
    return new Response(null, { status: 404 });
  }) as typeof fetch;
  const encode = (value: unknown) => Buffer.from(JSON.stringify(value)).toString("base64url");
  const sign = async (claims: Record<string, unknown>, header: Record<string, unknown> = { alg, kid: "k1" }) => {
    const input = `${encode(header)}.${encode(claims)}`;
    const signParams = alg === "ES256" ? { name: "ECDSA", hash: "SHA-256" } : params;
    const signature = await crypto.subtle.sign(signParams, pair.privateKey, new TextEncoder().encode(input));
    return `${input}.${Buffer.from(signature).toString("base64url")}`;
  };
  return { sign, asked };
}

const valid = () => ({ sub: "sb_1", email: "a@example.test", iss: ISSUER, exp: Date.now() / 1000 + 60 });

for (const alg of ["ES256", "RS256", "EdDSA"] as const) {
  test(`a ${alg} token signed by the project's key yields its subject`, async () => {
    const { sign } = await supabase(alg);
    const verify = supabaseJwtVerifier({ SUPABASE_URL: "https://auth.dari.test/" });
    expect(await verify(await sign(valid()))).toBe("sb_1");
  });
}

test("expired, foreign, unsigned, or incomplete tokens are refused", async () => {
  const { sign, asked } = await supabase("ES256");
  const verify = supabaseJwtVerifier({ SUPABASE_URL: "https://auth.dari.test" });
  const refused = async (token: string) =>
    expect(await verify(token).catch((error: unknown) => error)).toBeInstanceOf(InvalidSupabaseToken);

  await refused(await sign({ ...valid(), exp: Date.now() / 1000 - 1 }));
  await refused(await sign({ ...valid(), iss: "https://elsewhere.test" }));
  await refused(await sign({ ...valid(), email: undefined }));
  await refused(await sign({ ...valid(), email: "", phone: "" }));
  await refused(await sign(valid(), { alg: "HS256", kid: "k1" }));
  await refused(await sign(valid(), { alg: "ES256", kid: "unknown" }));
  const token = await sign(valid());
  await refused(`${token.slice(0, token.lastIndexOf(".") + 1)}${Buffer.from("forged").toString("base64url")}`);
  // Discovery is learned once.
  expect(asked.filter((url) => url.endsWith("openid-configuration"))).toHaveLength(1);
});

test("a phone-only token yields its subject", async () => {
  const { sign } = await supabase("ES256");
  const verify = supabaseJwtVerifier({ SUPABASE_URL: "https://auth.dari.test" });
  expect(await verify(await sign({ ...valid(), email: "", phone: "15551234567" }))).toBe("sb_1");
});

test("needs SUPABASE_URL", () => {
  expect(() => supabaseJwtVerifier({})).toThrow("SUPABASE_URL is not configured.");
});
