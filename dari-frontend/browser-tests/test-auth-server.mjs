import { createServer } from "node:http";
import { generateKeyPairSync, randomUUID, sign } from "node:crypto";
import { writeFileSync } from "node:fs";

const readyFile = process.env.BROWSER_TEST_AUTH_READY_FILE;
if (!readyFile) {
  throw new Error("BROWSER_TEST_AUTH_READY_FILE is required.");
}

const publicHost = process.env.BROWSER_TEST_AUTH_PUBLIC_HOST;
if (!publicHost) {
  throw new Error("BROWSER_TEST_AUTH_PUBLIC_HOST is required.");
}

const { privateKey, publicKey } = generateKeyPairSync("rsa", {
  modulusLength: 2048,
});
const keyId = "dari-browser-test-key";
const publicJwk = publicKey.export({ format: "jwk" });
const refreshTokens = new Map();
let issuer = "";

function json(response, status, body) {
  response.writeHead(status, {
    "Access-Control-Allow-Headers":
      "authorization, apikey, content-type, x-client-info, x-supabase-api-version",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Origin": "*",
    "Content-Type": "application/json",
  });
  response.end(JSON.stringify(body));
}

function base64url(value) {
  return Buffer.from(value).toString("base64url");
}

function issueAccessToken(user) {
  const issuedAt = Math.floor(Date.now() / 1000);
  const header = base64url(
    JSON.stringify({ alg: "RS256", kid: keyId, typ: "JWT" }),
  );
  const payload = base64url(
    JSON.stringify({
      iss: issuer,
      aud: "authenticated",
      exp: issuedAt + 3600,
      iat: issuedAt,
      sub: user.id,
      email: user.email,
      role: "authenticated",
      session_id: randomUUID(),
      app_metadata: { provider: "email", providers: ["email"] },
      user_metadata: { full_name: user.user_metadata.full_name },
      amr: [{ method: "magiclink", timestamp: issuedAt }],
    }),
  );
  const signingInput = `${header}.${payload}`;
  const signature = sign("RSA-SHA256", Buffer.from(signingInput), privateKey);
  return `${signingInput}.${signature.toString("base64url")}`;
}

function userBody(id, email, displayName) {
  const now = new Date().toISOString();
  return {
    id,
    aud: "authenticated",
    role: "authenticated",
    email,
    email_confirmed_at: now,
    phone: "",
    confirmed_at: now,
    last_sign_in_at: now,
    app_metadata: { provider: "email", providers: ["email"] },
    user_metadata: { full_name: displayName },
    identities: [],
    created_at: now,
    updated_at: now,
    is_anonymous: false,
  };
}

function sessionBody(user, refreshToken) {
  return {
    access_token: issueAccessToken(user),
    token_type: "bearer",
    expires_in: 3600,
    expires_at: Math.floor(Date.now() / 1000) + 3600,
    refresh_token: refreshToken,
    user,
  };
}

function bearerUser(request) {
  const token = request.headers.authorization?.replace(/^Bearer\s+/i, "");
  if (!token) return null;
  const encodedPayload = token.split(".")[1];
  if (!encodedPayload) return null;
  try {
    const payload = JSON.parse(
      Buffer.from(encodedPayload, "base64url").toString("utf8"),
    );
    if (typeof payload.sub !== "string" || typeof payload.email !== "string") {
      return null;
    }
    return userBody(
      payload.sub,
      payload.email,
      payload.user_metadata?.full_name ?? "Browser Test User",
    );
  } catch {
    return null;
  }
}

async function requestBody(request) {
  const chunks = [];
  for await (const chunk of request) chunks.push(chunk);
  const raw = Buffer.concat(chunks).toString("utf8");
  if (!raw) return {};
  const contentType = request.headers["content-type"] ?? "";
  if (contentType.includes("application/json")) return JSON.parse(raw);
  return Object.fromEntries(new URLSearchParams(raw));
}

const server = createServer(async (request, response) => {
  if (request.method === "OPTIONS") {
    json(response, 204, {});
    return;
  }

  const url = new URL(request.url ?? "/", issuer || "http://127.0.0.1");
  if (request.method === "GET" && url.pathname === "/health") {
    json(response, 200, { status: "ok" });
    return;
  }
  if (
    request.method === "GET" &&
    url.pathname === "/auth/v1/.well-known/openid-configuration"
  ) {
    json(response, 200, {
      issuer,
      jwks_uri: `${issuer}/.well-known/jwks.json`,
      authorization_endpoint: `${issuer}/authorize`,
      token_endpoint: `${issuer}/token`,
      userinfo_endpoint: `${issuer}/user`,
    });
    return;
  }
  if (
    request.method === "GET" &&
    url.pathname === "/auth/v1/.well-known/jwks.json"
  ) {
    json(response, 200, {
      keys: [
        {
          ...publicJwk,
          alg: "RS256",
          kid: keyId,
          use: "sig",
        },
      ],
    });
    return;
  }
  if (request.method === "GET" && url.pathname === "/test/session") {
    const id = url.searchParams.get("subject");
    const email = url.searchParams.get("email");
    const displayName =
      url.searchParams.get("display_name") ?? "Browser Test User";
    if (!id || !email) {
      json(response, 400, { error: "subject and email are required" });
      return;
    }
    const user = userBody(id, email, displayName);
    const refreshToken = `browser-refresh-${randomUUID()}`;
    refreshTokens.set(refreshToken, user);
    json(response, 200, sessionBody(user, refreshToken));
    return;
  }
  if (request.method === "GET" && url.pathname === "/auth/v1/user") {
    const user = bearerUser(request);
    json(
      response,
      user ? 200 : 401,
      user ?? { message: "Invalid browser test token" },
    );
    return;
  }
  if (request.method === "POST" && url.pathname === "/auth/v1/token") {
    const body = await requestBody(request);
    const refreshToken = body.refresh_token;
    const user =
      typeof refreshToken === "string" ? refreshTokens.get(refreshToken) : null;
    if (!user || typeof refreshToken !== "string") {
      json(response, 400, { error: "invalid_grant" });
      return;
    }
    json(response, 200, sessionBody(user, refreshToken));
    return;
  }

  json(response, 404, { error: "not_found" });
});

server.listen(0, "0.0.0.0", () => {
  const address = server.address();
  if (!address || typeof address === "string") {
    throw new Error("Could not resolve browser test auth server port.");
  }
  issuer = `http://${publicHost}:${address.port}/auth/v1`;
  writeFileSync(readyFile, `${address.port}\n`, { encoding: "utf8" });
});

for (const signalName of ["SIGINT", "SIGTERM"]) {
  process.on(signalName, () => server.close(() => process.exit(0)));
}
