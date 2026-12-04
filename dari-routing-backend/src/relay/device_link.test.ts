import { Database } from "bun:sqlite";
import { SQL } from "bun";
import { randomBytes } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterAll, beforeAll, expect, test } from "bun:test";
import { linkHash } from "@mupt-ai/dari-gateway/link/grants";
import { secretBoxFromEnv } from "@mupt-ai/dari-gateway/self_host/secret_box";
import { anthropicReply } from "@mupt-ai/dari-gateway/self_host/stub_gateway";
import { SubscriptionStore } from "@mupt-ai/dari-gateway/self_host/subscriptions/index";
import { tokens } from "@mupt-ai/dari-gateway/self_host/subscriptions/test_support";

import type { RoutingDb } from "../db/client";
import { newId } from "../db/ids";
import { adminSql, describeWithDatabase, seedOrganization, TEST_DATABASE_URL, writerSql } from "../db/test_support";
import { createPairing } from "../store/link_devices";
import { startRelay } from "./relay";

/**
 * A Dari Link request for a plan on the user's computer, end to end: an app's
 * Link token calls the hosted routing service (its own process), which serves
 * the grant's device plan through the relay to the computer's own Dari
 * gateway (its own process), which calls the provider on the plan's token and
 * streams the answer back. Each runs as its own process so no other test
 * file's module mocks reach it. The provider is a local stand-in.
 */

const SECRET = "relay-secret";
const MODEL = "anthropic/claude-sonnet-5-5";
const CLAUDE_CODE = {
  "anthropic-version": "2023-06-01",
  "content-type": "application/json",
  "user-agent": "claude-cli/2.1.300 (external, cli)",
  "x-app": "cli",
  "x-claude-code-session-id": "11111111-1111-4111-8111-111111111111",
};

type ProviderCall = { token: string | null; userAgent: string | null; app: string | null };

async function freePort(): Promise<number> {
  const probe = Bun.serve({ port: 0, fetch: () => new Response() });
  const port = probe.port!;
  await probe.stop(true);
  return port;
}

async function until<T>(read: () => Promise<T | undefined | null | false>, what: string): Promise<T> {
  for (let attempt = 0; attempt < 400; attempt += 1) {
    const found = await read();
    if (found !== undefined && found !== null && found !== false) return found;
    await Bun.sleep(25);
  }
  throw new Error(`timed out waiting for ${what}`);
}

describeWithDatabase("a Link request served by a plan on the user's computer", () => {
  let admin: SQL;
  let writer: SQL;
  const stops: Array<() => unknown> = [];
  const providerCalls: ProviderCall[] = [];
  let providerUrl: string;
  let relayUrl: string;
  let routingUrl: string;

  beforeAll(async () => {
    admin = adminSql();
    writer = await writerSql();
    const db: RoutingDb = { run: (use) => use(writer), close: async () => {} };

    // The provider: Anthropic's Messages API, for plans' tokens and API keys alike.
    const provider = Bun.serve({
      port: 0,
      hostname: "127.0.0.1",
      fetch(request) {
        if (!new URL(request.url).pathname.endsWith("/messages")) return Response.json({ data: [] });
        providerCalls.push({
          token: request.headers.get("authorization")?.replace("Bearer ", "") ?? request.headers.get("x-api-key"),
          userAgent: request.headers.get("user-agent"),
          app: request.headers.get("x-app"),
        });
        return anthropicReply();
      },
    });
    providerUrl = `http://127.0.0.1:${provider.port}`;
    stops.push(() => provider.stop(true));

    const relay = startRelay(0, { db: () => db, secret: SECRET });
    relayUrl = `http://127.0.0.1:${relay.port}`;
    stops.push(() => void relay.stop(true));

    const port = await freePort();
    routingUrl = `http://127.0.0.1:${port}`;
    const routing = Bun.spawn(
      [process.execPath, "--preload", fileURLToPath(new URL("./standin_provider_preload.ts", import.meta.url)),
        fileURLToPath(new URL("../http/server.ts", import.meta.url))],
      {
        env: {
          PATH: process.env.PATH ?? "",
          PORT: String(port),
          STANDIN_ANTHROPIC_URL: providerUrl,
          DARI_ROUTING_DATABASE_URL: TEST_DATABASE_URL!,
          DARI_ACTIVITY_DATABASE_URL: TEST_DATABASE_URL!,
          CREDENTIALS_CIPHER_BACKEND: "insecure",
          OBJECT_STORE_BACKEND: "filesystem",
          OBJECT_STORE_FILESYSTEM_ROOT: mkdtempSync(join(tmpdir(), "dari-routing-objects-")),
          ROUTING_LOG_BUCKET: "local-routing-logs",
          DARI_CONVERSATION_TITLE_MODEL: "openai/gpt-5.6-luna",
          DARI_LINK_SESSION_SECRET: "link-session-secret",
          DARI_LINK_RELAY_URL: relayUrl,
          DARI_LINK_RELAY_SECRET: SECRET,
          DARI_ROUTING_PUBLIC_URL: "https://routing.example.test",
          DARI_ENV: "test",
        },
        stdout: "ignore",
        stderr: "inherit",
      },
    );
    stops.push(async () => {
      routing.kill();
      await routing.exited;
    });
    await until(async () => (await fetch(`${routingUrl}/healthz`).catch(() => null))?.ok, "the routing service");
  });

  afterAll(async () => {
    for (const stop of stops.splice(0).reverse()) await stop();
    await writer.close();
    await admin.close();
  });

  // A user with a computer paired through the routing service, its gateway
  // running with one Claude plan, and a grant of that plan to an app.
  async function userWithComputer(options: { apiKey?: string } = {}) {
    const { organizationId, userId } = await seedOrganization(admin);
    await admin`UPDATE organizations SET personal_owner_user_id = ${userId} WHERE id = ${organizationId}`;
    const { code } = await createPairing(admin, userId);
    const gatewayId = newId("gw");
    const paired = await fetch(`${routingUrl}/v1/link/devices/pair`, {
      method: "POST",
      body: JSON.stringify({ code, gateway_id: gatewayId, name: "Ada's MacBook", platform: "darwin", version: "1.0.0" }),
    });
    expect(paired.status).toBe(200);
    const { device_token: deviceToken, relay_url: pairedRelay } = await paired.json() as { device_token: string; relay_url: string };
    expect(pairedRelay).toBe(relayUrl);

    // The computer's gateway, as `dari link pair` starts it.
    const dir = mkdtempSync(join(tmpdir(), "dari-device-"));
    const configPath = join(dir, "dari-gateway.yaml");
    writeFileSync(configPath, `
routers:
  default:
    models: [${MODEL}]
providers:
  anthropic:
    baseUrl: ${providerUrl}
    api: anthropic-messages
    apiKeyEnv: OPERATOR_ANTHROPIC_KEY
`);
    const encryptionKey = randomBytes(32).toString("base64");
    const dbPath = join(dir, "gateway.db");
    const local = new Database(dbPath, { create: true });
    new SubscriptionStore(local, secretBoxFromEnv(encryptionKey)).connect(
      { ...tokens({ accessToken: "sk-ant-oat01-ada", accountEmail: "ada@example.com" }), expiresAt: new Date(Date.now() + 3_600_000) },
      null,
    );
    local.close();
    const portFile = join(dir, "port");
    const gateway = Bun.spawn([process.execPath, fileURLToPath(import.meta.resolve("@mupt-ai/dari-gateway/self_host/main"))], {
      env: {
        PATH: process.env.PATH ?? "",
        DARI_GATEWAY_KEYS: "gw-key",
        DARI_GATEWAY_CONFIG: configPath,
        DARI_GATEWAY_DB: dbPath,
        DARI_GATEWAY_ENCRYPTION_KEY: encryptionKey,
        DARI_GATEWAY_ID: gatewayId,
        DARI_GATEWAY_NAME: "Ada's MacBook",
        DARI_LINK_RELAY_URL: pairedRelay,
        DARI_LINK_DEVICE_TOKEN: deviceToken,
        OPERATOR_ANTHROPIC_KEY: "operator-key",
        DARI_SESSION_PORT_FILE: portFile,
        PORT: "0",
      },
      stdout: "ignore",
      stderr: "inherit",
    });
    const stopGateway = async () => {
      gateway.kill();
      await gateway.exited;
    };
    stops.push(stopGateway);
    await until(async () => existsSync(portFile) && readFileSync(portFile, "utf8"), "the computer's gateway");
    const [plan] = await until(async () => {
      const rows = await admin`SELECT id FROM link_device_plans WHERE device_id = ${gatewayId} AND deleted_at IS NULL`;
      return rows.length > 0 && rows;
    }, "the computer's plans");
    const devicePlanId: string = plan.id;

    const credentialIds = [devicePlanId];
    if (options.apiKey !== undefined) {
      // An own key owes the router fee, so its organization has credits.
      await admin`
        INSERT INTO organization_credit_grants (id, organization_id, amount_usd, grant_kind)
        VALUES (${newId("ocg")}, ${organizationId}, 5, 'test')
      `;
      const keyId = newId("cred");
      await admin`
        INSERT INTO organization_credentials (
          id, owner_user_id, scope, name, provider, credential_kind, ciphertext, kms_key_name,
          value_fingerprint, created_by_user_id, updated_by_user_id
        ) VALUES (
          ${keyId}, ${userId}, 'user', ${newId("PROVIDER_ANTHROPIC")}, 'anthropic', 'secret',
          ${Buffer.from(options.apiKey).toString("base64")}, 'test-kms://local', 'f', ${userId}, ${userId}
        )
      `;
      credentialIds.push(keyId);
    }
    const appId = newId("lnk");
    await admin`INSERT INTO link_apps (id, organization_id, name, redirect_uris) VALUES (${appId}, ${organizationId}, 'Notes', '[]'::jsonb)`;
    const grantId = newId("lgr");
    await admin`
      INSERT INTO link_grants (id, app_id, user_id, organization_id, credential_ids)
      VALUES (${grantId}, ${appId}, ${userId}, ${organizationId}, ${JSON.stringify(credentialIds)}::jsonb)
    `;
    const access = `dlk_at_${newId("t")}`;
    await admin`
      INSERT INTO link_tokens (token_hash, grant_id, kind, expires_at)
      VALUES (${linkHash(access)}, ${grantId}, 'access', now() + interval '1 hour')
    `;
    return { gatewayId, devicePlanId, grantId, access, stopGateway };
  }

  const ask = (access: string, client: Record<string, string> = CLAUDE_CODE) =>
    fetch(`${routingUrl}/v1/messages`, {
      method: "POST",
      headers: { ...client, authorization: `Bearer ${access}` },
      body: JSON.stringify({ model: MODEL, max_tokens: 16, stream: true, messages: [{ role: "user", content: "hi" }] }),
    });

  test("the computer serves the request on its plan's own token, and the app's usage names the plan", async () => {
    const { devicePlanId, grantId, access } = await userWithComputer();
    const response = await ask(access);
    const body = await response.text();
    expect(response.status).toBe(200);
    expect(body).toContain("hi");
    // The plan's token, with the client's own headers: a Claude plan serves only Claude Code.
    expect(providerCalls.at(-1)).toEqual({ token: "sk-ant-oat01-ada", userAgent: expect.stringContaining("claude-cli"), app: "cli" });
    const [usage] = await until(async () => {
      const rows = await admin`SELECT credential_id, model FROM link_usage WHERE grant_id = ${grantId}`;
      return rows.length > 0 && rows;
    }, "the request's usage");
    expect(usage).toEqual({ credential_id: devicePlanId, model: MODEL });
  });

  test("with its only plan's computer offline, the app is told so", async () => {
    const { gatewayId, access, stopGateway } = await userWithComputer();
    await stopGateway();
    await until(async () => (await admin`SELECT connected FROM link_devices WHERE id = ${gatewayId}`)[0].connected === false, "the disconnect");
    const response = await ask(access);
    expect(response.status).toBe(424);
    expect(await response.json()).toMatchObject({ error: { code: "link_device_offline" } });

    // Gone only since resolve last looked: the relay's answer reaches the app.
    await admin`UPDATE link_devices SET connected = true, last_seen_at = now() WHERE id = ${gatewayId}`;
    const dropped = await ask(access);
    expect(dropped.status).toBe(503);
    expect(await dropped.json()).toMatchObject({ error: { code: "link_device_offline" } });
  });

  test("a computer that drops after resolve chose it fails over to the grant's API key", async () => {
    const { gatewayId, access, stopGateway } = await userWithComputer({ apiKey: "sk-ant-api-user" });
    await stopGateway();
    await until(async () => (await admin`SELECT connected FROM link_devices WHERE id = ${gatewayId}`)[0].connected === false, "the disconnect");
    // Still online as far as resolve knows: seen a moment ago.
    await admin`UPDATE link_devices SET connected = true, last_seen_at = now() WHERE id = ${gatewayId}`;
    const before = providerCalls.length;
    const response = await ask(access);
    expect(response.status).toBe(200);
    expect(await response.text()).toContain("hi");
    expect(providerCalls.slice(before).map((call) => call.token)).toEqual(["sk-ant-api-user"]);
  });

  test("a Claude plan on the computer serves only Claude Code; another app's request goes to the grant's API key", async () => {
    const { access } = await userWithComputer({ apiKey: "sk-ant-api-user" });
    const before = providerCalls.length;
    const response = await ask(access, {});
    expect(response.status).toBe(200);
    expect(providerCalls.slice(before).map((call) => call.token)).toEqual(["sk-ant-api-user"]);
  });

  test("a wrong pairing code is refused, and the routing service keeps serving", async () => {
    const pair = () => fetch(`${routingUrl}/v1/link/devices/pair`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ code: "ZZZ-999", gateway_id: "gw_wrong_code", name: "Ada's MacBook", platform: "darwin", version: "1" }),
    });
    expect((await pair()).status).toBe(400);
    await Bun.sleep(300);
    expect((await pair()).status).toBe(400);
    expect((await fetch(`${routingUrl}/healthz`)).ok).toBe(true);
  });
});
