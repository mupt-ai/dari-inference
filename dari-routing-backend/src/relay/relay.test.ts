import type { SQL } from "bun";
import { afterAll, beforeAll, expect, test } from "bun:test";
import { HttpError } from "@mupt-ai/dari-gateway/http/errors";
import { XAI_APPROVAL_PENDING } from "@mupt-ai/dari-gateway/self_host/subscriptions/oauth";

import { credentialCipher } from "../credentials/cipher";
import type { RoutingDb } from "../db/client";
import { newId } from "../db/ids";
import { adminSql, describeWithDatabase, seedOrganization, writerSql } from "../db/test_support";
import { handleDevicePair, handleDeviceRelay, handleDeviceUnpair } from "../ingress/link_devices";
import { linkUserStore, type LinkUserStore } from "../store/link_users";
import { startRelay } from "./relay";

/**
 * Dari Link's device plans end to end: a computer pairs, keeps its WebSocket
 * open to a real relay, reports its plans, and serves what the routing
 * service tunnels to it. The computer here is a scripted WebSocket client
 * speaking the relay protocol.
 */

const SECRET = "relay-secret";

type RequestFrame = { type: "request"; id: string; method: string; path: string; headers: Record<string, string>; body: string | null };

/** A computer on the relay: answers each request with `serve`'s status, headers, and chunks. */
class Device {
  readonly requests: RequestFrame[] = [];
  closed: Promise<number>;
  private socket: WebSocket;

  constructor(
    relayUrl: string,
    credential: string,
    readonly id: string,
    private readonly serve: (frame: RequestFrame) => { status: number; headers?: Record<string, string>; chunks?: string[] },
  ) {
    this.socket = new WebSocket(`${relayUrl.replace(/^http/, "ws")}/v1/device/connect`, {
      headers: { authorization: `Bearer ${credential}`, "x-dari-gateway-id": id, "x-dari-gateway-name": encodeURIComponent("Ada's MacBook") },
    } as unknown as string[]);
    this.closed = new Promise((resolve) => {
      this.socket.onclose = (event) => resolve(event.code);
    });
    this.socket.onmessage = (event) => {
      const frame = JSON.parse(String(event.data));
      if (frame.type !== "request") return;
      this.requests.push(frame);
      const answer = this.serve(frame);
      this.send({ type: "response", id: frame.id, status: answer.status, headers: answer.headers ?? { "content-type": "application/json" } });
      for (const chunk of answer.chunks ?? []) this.send({ type: "data", id: frame.id, data: Buffer.from(chunk).toString("base64") });
      this.send({ type: "end", id: frame.id });
    };
  }

  async open(): Promise<void> {
    if (this.socket.readyState === WebSocket.OPEN) return;
    await new Promise((resolve, reject) => {
      this.socket.onopen = resolve;
      this.socket.onerror = reject;
    });
  }

  send(frame: Record<string, unknown>): void {
    this.socket.send(JSON.stringify(frame));
  }

  /** Ping, and wait for the relay's pong (or its close). */
  async ping(): Promise<void> {
    const pong = new Promise<void>((resolve) => {
      const previous = this.socket.onmessage;
      this.socket.onmessage = (event) => {
        if (JSON.parse(String(event.data)).type === "pong") resolve();
        previous?.call(this.socket, event);
      };
      void this.closed.then(() => resolve());
    });
    this.send({ type: "ping" });
    await pong;
  }

  close(): void {
    this.socket.close();
  }
}

async function failure(promise: Promise<unknown>): Promise<HttpError> {
  try {
    await promise;
  } catch (error) {
    if (error instanceof HttpError) return error;
    throw error;
  }
  throw new Error("expected a failure");
}

// Until `check` holds, for a write the relay makes after a frame arrives.
async function eventually(check: () => Promise<boolean>): Promise<void> {
  for (let attempt = 0; attempt < 50; attempt += 1) {
    if (await check()) return;
    await Bun.sleep(20);
  }
  throw new Error("timed out");
}

describeWithDatabase("Dari Link devices over the relay", () => {
  let admin: SQL;
  let writer: SQL;
  let db: () => RoutingDb;
  let relay: ReturnType<typeof startRelay>;
  let relayUrl: string;
  let store: LinkUserStore;
  const env = () => ({ DARI_LINK_RELAY_URL: relayUrl, DARI_LINK_RELAY_SECRET: SECRET });

  beforeAll(async () => {
    admin = adminSql();
    writer = await writerSql();
    const routingDb: RoutingDb = { run: (use) => use(writer), close: async () => {} };
    db = () => routingDb;
    relay = startRelay(0, { db, secret: SECRET });
    relayUrl = `http://127.0.0.1:${relay.port}`;
    store = linkUserStore({
      db,
      cipher: () => credentialCipher({ CREDENTIALS_CIPHER_BACKEND: "insecure" }),
      verifyJwt: () => async () => {
        throw new Error("No sessions in these tests.");
      },
      fetch: (url, init) => fetch(url, init),
      relay: () => ({ url: relayUrl, secret: SECRET }),
      deviceKinds: () => ["openai_codex", "anthropic_claude_code"],
      publicUrl: () => "https://routing.example.test",
    });
  });

  afterAll(async () => {
    void relay.stop(true);
    await admin.close();
    await writer.close();
  });

  const pair = async (code: string, gatewayId: string) =>
    await handleDevicePair(new Request("http://routing.test/v1/link/devices/pair", {
      method: "POST",
      body: JSON.stringify({ code, gateway_id: gatewayId, name: "Ada's MacBook", platform: "darwin", version: "1.0.0" }),
    }), db, env());

  // A user with a paired, connected computer.
  async function pairedDevice(serve: ConstructorParameters<typeof Device>[3]) {
    const { userId } = await seedOrganization(admin);
    const pairing = await store.pairDevice(userId);
    const gatewayId = newId("gw");
    const paired = await pair(pairing.code, gatewayId);
    const { device_token: token } = await paired.json() as { device_token: string };
    const device = new Device(relayUrl, token, gatewayId, serve);
    await device.open();
    await eventually(async () => (await store.devices(userId)).some((candidate) => candidate.online));
    return { userId, device, token, pairing };
  }

  test("a code pairs a computer once, and the computer's plans join the user's", async () => {
    const { userId } = await seedOrganization(admin);
    const pairing = await store.pairDevice(userId);
    expect(pairing.code).toMatch(/^[0-9A-HJKMNP-TV-Z]{3}-[0-9A-HJKMNP-TV-Z]{3}$/);
    expect(pairing.appUrl).toBe(`dari://pair?code=${pairing.code}&url=https%3A%2F%2Frouting.example.test`);
    // Not prod, so the install names this Dari.
    expect(pairing.command).toBe(`curl -fsSL https://dari.dev/install.sh | bash -s -- --pair ${pairing.code} --url https://routing.example.test`);
    expect(await store.devices(userId)).toEqual([]);

    const gatewayId = newId("gw");
    // Typed in lowercase, without its dash, with an O for a zero: the same code.
    const typed = pairing.code.toLowerCase().replace("-", "").replace(/0/g, "o");
    const paired = await pair(typed, gatewayId);
    expect(paired.status).toBe(200);
    const body = await paired.json() as { device_token: string; relay_url: string; user: { email?: string } };
    expect(body.device_token).toStartWith("ldv_");
    expect(body.relay_url).toBe(relayUrl);
    expect(body.user.email).toBe(`${userId}@example.test`);
    expect((await pair(pairing.code, gatewayId)).status).toBe(400);
    // Paired, not yet connected.
    expect(await store.devices(userId)).toEqual([{ id: gatewayId, name: "Ada's MacBook", online: false }]);

    const device = new Device(relayUrl, body.device_token, gatewayId, () => ({ status: 404 }));
    await device.open();
    device.send({
      type: "plans",
      plans: [
        {
          id: "local-1", provider: "openai_codex", name: "CHATGPT", label: "Work", account_email: "ada@example.test",
          unavailable_until: null,
          usage: [{ minutes: 300, utilization: 0.25, resets_at: new Date(Date.now() + 3_600_000).toISOString() }],
          last_used_at: "2026-12-05T18:42:00.000Z",
        },
        // A computer's API keys are not its to offer.
        { id: "local-2", provider: "api_key", name: "OPENAI_API_KEY", label: null, account_email: null, unavailable_until: null, usage: [] },
      ],
    });
    await eventually(async () => (await store.plans(userId)).length === 1);
    const [plan] = await store.plans(userId);
    expect(plan).toMatchObject({
      provider: "openai_codex",
      label: "Work",
      accountEmail: "ada@example.test",
      unavailableUntil: null,
      usage: [{ minutes: 300, utilization: 0.25 }],
      lastUsedAt: "2026-12-05T18:42:00.000Z",
      device: { id: gatewayId, name: "Ada's MacBook", online: true },
    });
    expect(plan!.id).toStartWith("ldp_");
    expect(await store.plansWithIds([plan!.id])).toEqual([plan!]);

    // A plan the computer stops reporting is gone; the same plan back keeps its id.
    device.send({ type: "plans", plans: [] });
    await eventually(async () => (await store.plans(userId)).length === 0);
    device.send({ type: "plans", plans: [{ id: "local-1", provider: "openai_codex", name: "CHATGPT", label: null, account_email: null, unavailable_until: null, usage: [] }] });
    await eventually(async () => (await store.plans(userId)).length === 1);
    expect((await store.plans(userId))[0]!.id).toBe(plan!.id);

    device.close();
    await eventually(async () => !(await store.devices(userId))[0]!.online);

    // Paired to this user, the computer cannot be paired to another while it stands.
    const other = await seedOrganization(admin);
    const theirs = await store.pairDevice(other.userId);
    expect(await (await pair(theirs.code, gatewayId)).json()).toMatchObject({ error: { code: "conflict_error" } });
  });

  test("a sign-in runs on the computer, and Link finishes it once the computer has the plan", async () => {
    let completions = 0;
    const { userId, device } = await pairedDevice((frame) => {
      if (frame.path === "/v1/subscriptions/oauth/sessions") {
        return {
          status: 201,
          chunks: [JSON.stringify({ session_token: "sess-1", authorization_url: "https://auth.openai.com/authorize", user_code: null })],
        };
      }
      completions += 1;
      // The browser on the computer has not come back yet (as a gateway says
      // it now, then as an older one did), then it has.
      if (completions === 1) return { status: 202, chunks: [JSON.stringify({ detail: "Waiting." })] };
      if (completions === 2) return { status: 400, chunks: [JSON.stringify({ detail: XAI_APPROVAL_PENDING })] };
      return {
        status: 200,
        chunks: [JSON.stringify({ id: "local-9", name: "OPENAI_CODEX", label: null, oauth_provider: "openai_codex", safe_metadata: { account_email: "ada@example.test" } })],
      };
    });
    const started = await store.startConnect("openai_codex", userId);
    expect(started).toEqual({
      session: expect.stringMatching(/^device\./),
      authorizationUrl: "https://auth.openai.com/authorize",
      userCode: null,
      onDevice: { device: { id: device.id, name: "Ada's MacBook", online: true } },
    });
    expect(device.requests[0]).toMatchObject({ method: "POST", path: "/v1/subscriptions/oauth/sessions" });
    expect(JSON.parse(Buffer.from(device.requests[0]!.body!, "base64").toString())).toEqual({ provider: "openai_codex", sign_in: "chatgpt" });
    // The relay's secret is the relay's; the computer never sees it.
    expect(device.requests[0]!.headers.authorization).toBeUndefined();

    expect(await store.completeConnect(userId, started.session, "")).toBeNull();
    expect(await store.completeConnect(userId, started.session, "")).toBeNull();
    const added = await store.completeConnect(userId, started.session, "");
    expect(added).toEqual({ subject: userId, credentialId: expect.stringMatching(/^ldp_/) });
    expect(JSON.parse(Buffer.from(device.requests[3]!.body!, "base64").toString())).toEqual({
      session_token: "sess-1",
      authorization_response: "",
    });
    expect((await store.plans(userId)).map((plan) => plan.id)).toEqual([added!.credentialId]);
    // Another user cannot finish a sign-in on this computer.
    const other = await seedOrganization(admin);
    expect(await failure(store.completeConnect(other.userId, started.session, ""))).toMatchObject({ status: 400 });
    // A kind Link does not serve from computers is not offered.
    expect(await failure(store.startConnect("xai_grok", userId))).toMatchObject({ status: 400 });
    device.close();
  });

  test("removing a plan signs it out on the computer, which must be online", async () => {
    const { userId, device } = await pairedDevice(() => ({ status: 200, chunks: ["{}"] }));
    device.send({ type: "plans", plans: [{ id: "local-1", provider: "anthropic_claude_code", name: "CLAUDE", label: null, account_email: null, unavailable_until: null, usage: [] }] });
    await eventually(async () => (await store.plans(userId)).length === 1);
    const [plan] = await store.plans(userId);
    expect(await store.removePlan(userId, plan!.id)).toBe(true);
    expect(device.requests.at(-1)).toMatchObject({ method: "DELETE", path: "/v1/subscriptions/local-1?scope=user" });
    expect(await store.plans(userId)).toEqual([]);
    expect(await store.removePlan(userId, plan!.id)).toBe(false);

    // A plan on a computer that is offline stays: the computer has to sign it out.
    device.send({ type: "plans", plans: [{ id: "local-2", provider: "openai_codex", name: "CHATGPT", label: null, account_email: null, unavailable_until: null, usage: [] }] });
    await eventually(async () => (await store.plans(userId)).length === 1);
    const [kept] = await store.plans(userId);
    device.close();
    await device.closed;
    expect(await failure(store.removePlan(userId, kept!.id))).toMatchObject({ status: 409, code: "link_device_offline" });
    expect((await store.plans(userId)).map((entry) => entry.id)).toEqual([kept!.id]);
  });

  test("the user's name for a computer outlasts the name it reports", async () => {
    const { userId, device } = await pairedDevice(() => ({ status: 200, chunks: ["{}"] }));
    const [paired] = await store.devices(userId);
    expect(await store.renameDevice(userId, device.id, "Work Mac")).toBe(true);
    // The connection that is open reported the computer's own name; the user's stands.
    expect((await store.devices(userId)).map((entry) => entry.name)).toEqual(["Work Mac"]);
    expect((await store.plans(userId)).every((plan) => plan.device?.name === "Work Mac")).toBe(true);
    // An empty name goes back to the computer's own; another user's computer is not theirs to name.
    expect(await store.renameDevice(userId, device.id, "")).toBe(true);
    expect((await store.devices(userId)).map((entry) => entry.name)).toEqual([paired!.name]);
    const other = await seedOrganization(admin);
    expect(await store.renameDevice(other.userId, device.id, "Mine")).toBe(false);

    // Removed and paired to that user, the computer does not carry the first user's name for it.
    expect(await store.renameDevice(userId, device.id, "Work Mac")).toBe(true);
    expect(await store.removeDevice(userId, device.id)).toBe(true);
    expect((await pair((await store.pairDevice(other.userId)).code, device.id)).status).toBe(200);
    expect((await store.devices(other.userId)).map((entry) => entry.name)).toEqual([paired!.name]);
  });

  test("removing the computer ends its connection", async () => {
    const { userId, device, token } = await pairedDevice(() => ({ status: 200, chunks: ["{}"] }));
    expect(await store.removeDevice(userId, device.id)).toBe(true);
    expect(await store.devices(userId)).toEqual([]);
    // Its next ping learns it was removed, with the code that stops it retrying.
    await device.ping();
    expect(await device.closed).toBe(4001);
    expect((await failure(store.startConnect("anthropic_claude_code", userId)))).toMatchObject({ status: 409, code: "link_device_required" });
    // Its token no longer connects, and no longer unpairs.
    const again = new Device(relayUrl, token, device.id, () => ({ status: 200 }));
    expect(await again.closed).toBe(4001);
    const unpair = await handleDeviceUnpair(new Request("http://routing.test/v1/link/devices/unpair", {
      method: "POST",
      headers: { authorization: `Bearer ${token}` },
    }), db);
    expect(unpair.status).toBe(401);
  });

  test("the computer unpairs itself with its token", async () => {
    const { userId, device, token } = await pairedDevice(() => ({ status: 200 }));
    const unpair = await handleDeviceUnpair(new Request("http://routing.test/v1/link/devices/unpair", {
      method: "POST",
      headers: { authorization: `Bearer ${token}` },
    }), db);
    expect(unpair.status).toBe(200);
    expect(await store.devices(userId)).toEqual([]);
    device.close();
  });

  test("the routing service's calls stream through to the computer, and only with the relay's secret", async () => {
    const { userId, device } = await pairedDevice(() => ({
      status: 200,
      headers: { "content-type": "text/event-stream", "x-request-id": "device-request" },
      chunks: ["data: one\n\n", "data: two\n\n"],
    }));
    const call = (headers: Record<string, string>, gatewayId = device.id) =>
      fetch(`${relayUrl}/internal/devices/${gatewayId}/v1/responses`, {
        method: "POST",
        headers: { "content-type": "application/json", ...headers },
        body: JSON.stringify({ model: "dari/model/openai/gpt-5.5" }),
      });
    const response = await call({ authorization: `Bearer ${SECRET}`, "x-dari-device-plan": "local-1", "user-agent": "codex/1" });
    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toBe("text/event-stream");
    // Hosted Dari answers with its own request id.
    expect(response.headers.get("x-request-id")).toBeNull();
    expect(await response.text()).toBe("data: one\n\ndata: two\n\n");
    expect(device.requests[0]).toMatchObject({
      method: "POST",
      path: "/v1/responses",
      headers: { "x-dari-device-plan": "local-1", "user-agent": "codex/1" },
    });

    // Anthropic's client sends the secret as its API key; the computer never sees it.
    expect((await call({ "x-api-key": SECRET })).status).toBe(200);
    expect(device.requests[1]!.headers["x-api-key"]).toBeUndefined();
    expect(device.requests[1]!.headers.authorization).toBeUndefined();

    expect((await call({ authorization: "Bearer wrong" })).status).toBe(401);
    expect((await call({ "x-api-key": "wrong" })).status).toBe(401);
    expect(device.requests).toHaveLength(2);
    const offline = await call({ authorization: `Bearer ${SECRET}` }, newId("gw"));
    expect(offline.status).toBe(503);
    expect(await offline.json()).toMatchObject({ error: { code: "link_device_offline" } });

    device.close();
    await eventually(async () => !(await store.devices(userId))[0]!.online);
    expect(await failure(store.startConnect("openai_codex", userId))).toMatchObject({ status: 409, code: "link_device_offline" });
  });

  test("a computer signed in with its user's Dari key is their device without pairing", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const key = `dari_${newId("key")}`;
    await admin`
      INSERT INTO organization_api_keys
        (id, organization_id, label, key_prefix, key_hash, key_kind, key_type, created_by_user_id, created_for_user_id)
      VALUES (${newId("oak")}, ${organizationId}, 'CLI', ${key.slice(0, 24)}, ${new Bun.CryptoHasher("sha256").update(key).digest("hex")},
        'MANUAL', 'routing', ${userId}, ${userId})
    `;
    const relayAnswer = await handleDeviceRelay(new Request("http://routing.test/v1/link/devices/relay", {
      headers: { authorization: `Bearer ${key}` },
    }), db, env());
    expect(await relayAnswer.json()).toEqual({ relay_url: relayUrl });

    const gatewayId = newId("gw");
    const device = new Device(relayUrl, key, gatewayId, () => ({ status: 200 }));
    await device.open();
    await eventually(async () => (await store.devices(userId)).some((candidate) => candidate.online));
    expect(await store.devices(userId)).toEqual([{ id: gatewayId, name: "Ada's MacBook", online: true }]);
    device.close();

    // Removed, it stays removed until it is paired again.
    await eventually(async () => !(await store.devices(userId))[0]!.online);
    await store.removeDevice(userId, gatewayId);
    expect(await new Device(relayUrl, key, gatewayId, () => ({ status: 200 })).closed).toBe(4001);
    // And a key that is not a Dari key is refused the same way.
    expect(await new Device(relayUrl, "dari_wrong", newId("gw"), () => ({ status: 200 })).closed).toBe(4001);
  });
  test("a computer that reconnects to another relay stays online when its old connection closes", async () => {
    const { userId, device, token } = await pairedDevice(() => ({ status: 200 }));
    const second = startRelay(0, { db, secret: SECRET });
    try {
      const moved = new Device(`http://127.0.0.1:${second.port}`, token, device.id, () => ({ status: 200 }));
      await moved.open();
      await moved.ping();
      // The old connection learns it was replaced at its next ping, and its
      // close leaves the computer connected through the new one.
      await device.ping();
      expect(await device.closed).toBe(4002);
      await Bun.sleep(100);
      expect(await store.devices(userId)).toEqual([{ id: device.id, name: "Ada's MacBook", online: true }]);
      moved.close();
      await eventually(async () => !(await store.devices(userId))[0]!.online);
    } finally {
      void second.stop(true);
    }
  });

  test("a Dari-key connection ends once its computer is paired to someone else", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const key = `dari_${newId("key")}`;
    await admin`
      INSERT INTO organization_api_keys
        (id, organization_id, label, key_prefix, key_hash, key_kind, key_type, created_by_user_id, created_for_user_id)
      VALUES (${newId("oak")}, ${organizationId}, 'CLI', ${key.slice(0, 24)}, ${new Bun.CryptoHasher("sha256").update(key).digest("hex")},
        'MANUAL', 'routing', ${userId}, ${userId})
    `;
    const gatewayId = newId("gw");
    const device = new Device(relayUrl, key, gatewayId, () => ({ status: 200 }));
    await device.open();
    await eventually(async () => (await store.devices(userId)).some((candidate) => candidate.online));

    await store.removeDevice(userId, gatewayId);
    const other = await seedOrganization(admin);
    expect((await pair((await store.pairDevice(other.userId)).code, gatewayId)).status).toBe(200);
    await device.ping();
    expect(await device.closed).toBe(4001);
  });
});
