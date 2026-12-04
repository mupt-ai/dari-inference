/* The Dari Link relay: the one place users' computers keep a connection to.

   Each paired computer (its local Dari gateway) keeps a WebSocket open at
   `/v1/device/connect`, reports the plans on it, and serves the requests the
   routing service tunnels to it through `/internal/devices/<gateway id>/...`.
   A plan's tokens never leave the computer; only requests and responses pass
   through here. The relay runs as one always-on instance, so the connections
   it holds are every connection there is.

   Frames are JSON text. Device to relay: `plans`, `ping`, and a request's
   `response` (status, headers), `data` (base64 chunks), and `end` (with
   `error` when the stream broke). Relay to device: `request`, `cancel`,
   `pong`. */

import { randomUUID, timingSafeEqual } from "node:crypto";
import type { Server, ServerWebSocket, SQL } from "bun";
import { HttpError, errorResponse } from "@mupt-ai/dari-gateway/http/errors";
import { isRecord } from "@mupt-ai/dari-router/policy-engine";

import { authenticateApiKey } from "../auth/api_keys";
import type { RoutingDb } from "../db/client";
import {
  connectDevice,
  DEVICE_TOKEN_PREFIX,
  deviceForToken,
  disconnectDevice,
  registerKeyDevice,
  reportedPlans,
  sha256,
  storeReportedPlans,
  touchDevice,
  type DeviceIdentity,
} from "../store/link_devices";

export const DEVICE_CONNECT_PATH = "/v1/device/connect";
export const INTERNAL_DEVICES_PREFIX = "/internal/devices/";
/** The close code that tells a computer its credential was revoked: stop retrying. */
export const REVOKED_CLOSE_CODE = 4001;
// Closes a connection another one took the computer from. The computer waits
// before it reconnects, so two gateways sharing an id do not trade it back and forth.
export const REPLACED_CLOSE_CODE = 4002;

// Headers that belong to one hop.
const HOP_HEADERS = ["connection", "content-length", "host", "keep-alive", "proxy-authorization", "te", "trailer", "transfer-encoding", "upgrade"];
// The relay's secret, in either header a caller's client sends it in, never reaches the computer.
const TUNNEL_DROPPED = new Set([...HOP_HEADERS, "authorization", "x-api-key"]);
// The computer's own request id never replaces the one hosted Dari answers with.
const DEVICE_RESPONSE_DROPPED = new Set([...HOP_HEADERS, "x-request-id", "content-encoding"]);
const MAX_FRAME_BYTES = 64 * 1024 * 1024;
const GATEWAY_ID = /^[A-Za-z0-9_.:-]{1,128}$/;

// A connected computer, or a connection refused for `refused`, which closes as it opens.
type DeviceSession = {
  deviceId: string;
  userId: string;
  tokenHash: string | null;
  identity: DeviceIdentity;
  // This connection, as the device's row names the one that holds it.
  connectionId: string;
  // Set once the socket closed, for a connect write still in flight.
  closed?: boolean;
  // The connect write, which the connection's frames wait for: one handled
  // before it would find the device held by the connection it replaced.
  connected?: Promise<void>;
};
type SocketData = DeviceSession | { refused: string };
type DeviceSocket = ServerWebSocket<SocketData>;

// A tunneled request waiting on, or streaming, the computer's response.
type Pending = {
  socket: DeviceSocket;
  respond: (response: Response) => void;
  stream: ReadableStreamDefaultController<Uint8Array> | null;
};

export type RelayDeps = {
  db: () => RoutingDb;
  /** `DARI_LINK_RELAY_SECRET`, which the routing service sends on every tunneled call. */
  secret: string;
};

/** The relay's HTTP and WebSocket handlers, for `Bun.serve`. */
export function createRelay(deps: RelayDeps) {
  const sockets = new Map<string, DeviceSocket>();
  const pending = new Map<string, Pending>();
  const run = <T>(use: (sql: SQL) => Promise<T>) => deps.db().run(use);

  const send = (socket: DeviceSocket, frame: Record<string, unknown>) => socket.send(JSON.stringify(frame));

  const finish = (id: string, error?: string) => {
    const entry = pending.get(id);
    if (entry === undefined) return;
    pending.delete(id);
    if (entry.stream === null) {
      entry.respond(offline("The computer closed the request before answering."));
    } else if (error === undefined) {
      entry.stream.close();
    } else {
      entry.stream.error(new Error(error));
    }
  };

  const receive = async (socket: DeviceSocket, session: DeviceSession, text: string) => {
    let frame: Record<string, unknown>;
    try {
      const parsed: unknown = JSON.parse(text);
      if (!isRecord(parsed)) return;
      frame = parsed;
    } catch {
      return;
    }
    const { deviceId, userId, tokenHash, connectionId } = session;
    // Presence, and whether this connection still holds the computer: one
    // unpaired or re-paired since it connected is told so, and one the
    // computer has replaced with a newer connection just ends.
    const stillPaired = async () => {
      const held = await run((sql) => touchDevice(sql, { id: deviceId, userId, tokenHash, connectionId }));
      if (held === "unpaired") socket.close(REVOKED_CLOSE_CODE, "This computer is no longer paired.");
      if (held === "replaced") socket.close(REPLACED_CLOSE_CODE, "Replaced by a newer connection.");
      return held === "held";
    };
    if (frame.type === "ping") {
      if (await stillPaired()) send(socket, { type: "pong" });
      return;
    }
    if (frame.type === "plans") {
      if (!(await stillPaired())) return;
      let plans;
      try {
        plans = reportedPlans(frame.plans);
      } catch (error) {
        console.error("link relay: malformed plans frame", deviceId, error instanceof Error ? error.message : error);
        return;
      }
      await run((sql) => storeReportedPlans(sql, { id: deviceId, userId }, plans));
      return;
    }
    const id = typeof frame.id === "string" ? frame.id : null;
    const entry = id === null ? undefined : pending.get(id);
    // Only the computer a request went to answers it.
    if (id === null || entry === undefined || entry.socket !== socket) return;
    if (frame.type === "response" && entry.stream === null && typeof frame.status === "number") {
      const headers = new Headers();
      if (isRecord(frame.headers)) {
        for (const [name, value] of Object.entries(frame.headers)) {
          if (typeof value === "string" && !DEVICE_RESPONSE_DROPPED.has(name.toLowerCase())) headers.set(name, value);
        }
      }
      const body = new ReadableStream<Uint8Array>({
        start(controller) {
          entry.stream = controller;
        },
        cancel() {
          // The caller went away mid-stream.
          if (pending.delete(id)) send(socket, { type: "cancel", id });
        },
      });
      entry.respond(new Response(body, { status: frame.status, headers }));
    } else if (frame.type === "data" && entry.stream !== null && typeof frame.data === "string") {
      entry.stream.enqueue(Buffer.from(frame.data, "base64"));
    } else if (frame.type === "end") {
      finish(id, typeof frame.error === "string" ? frame.error : undefined);
    }
  };

  // Hand one of the routing service's calls to the computer and stream back its answer.
  const tunnel = async (request: Request, url: URL): Promise<Response> => {
    if (!secretMatches(request.headers, deps.secret)) {
      throw new HttpError(401, "Missing or invalid relay secret.", "authentication_error");
    }
    const rest = url.pathname.slice(INTERNAL_DEVICES_PREFIX.length);
    const slash = rest.indexOf("/");
    const deviceId = decodeURIComponent(slash === -1 ? rest : rest.slice(0, slash));
    const path = slash === -1 ? "/" : rest.slice(slash);
    const socket = sockets.get(deviceId);
    if (socket === undefined) return offline("That computer is not connected to Dari right now.");
    const headers: Record<string, string> = {};
    for (const [name, value] of request.headers) if (!TUNNEL_DROPPED.has(name)) headers[name] = value;
    const body = request.body === null ? null : Buffer.from(await request.arrayBuffer());
    const id = randomUUID();
    const answered = new Promise<Response>((respond) => {
      pending.set(id, { socket, respond, stream: null });
    });
    send(socket, {
      type: "request",
      id,
      method: request.method,
      path: `${path}${url.search}`,
      headers,
      body: body === null || body.length === 0 ? null : body.toString("base64"),
    });
    request.signal.addEventListener("abort", () => {
      const entry = pending.get(id);
      if (entry === undefined) return;
      pending.delete(id);
      send(socket, { type: "cancel", id });
      entry.respond(offline("The request was canceled."));
      entry.stream?.error(new Error("canceled"));
    });
    return await answered;
  };

  // Who a connecting computer is: a device token from pairing, or its user's Dari key.
  // Each computer's connect writes, one after another in the order its connections opened.
  const connects = new Map<string, Promise<void>>();
  const inOrder = <T>(deviceId: string, write: () => Promise<T>): Promise<T> => {
    const result = (connects.get(deviceId) ?? Promise.resolve()).then(write);
    const settled = result.then(() => {}, () => {});
    connects.set(deviceId, settled);
    void settled.then(() => {
      if (connects.get(deviceId) === settled) connects.delete(deviceId);
    });
    return result;
  };

  const authenticate = async (request: Request): Promise<DeviceSession> => {
    const [scheme, credential] = (request.headers.get("authorization") ?? "").split(/\s+/, 2);
    if (scheme?.toLowerCase() !== "bearer" || !credential) {
      throw new HttpError(401, "Missing or invalid device credential.", "authentication_error");
    }
    const id = request.headers.get("x-dari-gateway-id")?.trim() ?? "";
    if (!GATEWAY_ID.test(id)) throw new HttpError(400, "X-Dari-Gateway-Id must name this gateway.", "invalid_request");
    const identity: DeviceIdentity = {
      id,
      name: decodedName(request.headers.get("x-dari-gateway-name")) || "Computer",
      platform: null,
      version: request.headers.get("x-dari-gateway-version")?.trim().slice(0, 64) || null,
    };
    if (credential.startsWith(DEVICE_TOKEN_PREFIX)) {
      const device = await run((sql) => deviceForToken(sql, credential));
      if (device === null) throw new HttpError(401, "This computer is no longer paired.", "authentication_error");
      if (device.id !== id) throw new HttpError(403, "This device token belongs to another computer.", "permission_denied");
      return { deviceId: id, userId: device.userId, tokenHash: sha256(credential), identity, connectionId: randomUUID() };
    }
    const userId = await run(async (sql) => {
      const auth = await authenticateApiKey(sql, credential, { requiredKeyType: null });
      if (auth === null) throw new HttpError(401, "Missing or invalid device credential.", "authentication_error");
      if (auth.credentialUserId === null) {
        throw new HttpError(403, "This API key acts for no user; sign in with `dari auth login`.", "permission_denied");
      }
      await registerKeyDevice(sql, auth.credentialUserId, identity);
      return auth.credentialUserId;
    });
    return { deviceId: id, userId, tokenHash: null, identity, connectionId: randomUUID() };
  };

  return {
    async fetch(request: Request, server: Server<SocketData>): Promise<Response | undefined> {
      const url = new URL(request.url);
      try {
        if (url.pathname === "/healthz") return Response.json({ ok: true });
        if (url.pathname === DEVICE_CONNECT_PATH && request.method === "GET") {
          // A WebSocket client cannot read a refused handshake's status, so
          // a refused credential is accepted and then closed with the code
          // that stops the computer retrying.
          let data: SocketData;
          try {
            data = await authenticate(request);
          } catch (error) {
            if (!(error instanceof HttpError) || (error.status !== 401 && error.status !== 403)) throw error;
            data = { refused: error.message };
          }
          if (server.upgrade(request, { data })) return undefined;
          throw new HttpError(426, "Connect with a WebSocket.", "invalid_request");
        }
        if (url.pathname.startsWith(INTERNAL_DEVICES_PREFIX)) return await tunnel(request, url);
        throw new HttpError(404, "Not found.", "not_found");
      } catch (error) {
        if (!(error instanceof HttpError)) console.error("link relay request failed", error);
        return errorResponse(error);
      }
    },
    websocket: {
      maxPayloadLength: MAX_FRAME_BYTES,
      // A computer pings every 25 seconds.
      idleTimeout: 120,
      async open(socket: DeviceSocket) {
        const session = socket.data;
        if ("refused" in session) {
          socket.close(REVOKED_CLOSE_CODE, session.refused);
          return;
        }
        const { deviceId, userId, tokenHash, identity, connectionId } = session;
        const previous = sockets.get(deviceId);
        sockets.set(deviceId, socket);
        // The same computer reconnected: its old connection is done.
        if (previous !== undefined && previous !== socket) previous.close(REPLACED_CLOSE_CODE, "Replaced by a newer connection.");
        let paired: boolean;
        // After any earlier connection's write for this computer, and not at
        // all once a newer one took over or this one closed: the newest
        // connection is the one the row names.
        const connecting = inOrder(deviceId, async () => {
          if (session.closed || sockets.get(deviceId) !== socket) return true;
          return await run((sql) => connectDevice(sql, { id: deviceId, userId, tokenHash, connectionId }, identity));
        });
        session.connected = connecting.then(() => {}, () => {});
        try {
          paired = await connecting;
          // It closed while that was written, after its own disconnect ran.
          if (session.closed) await run((sql) => disconnectDevice(sql, deviceId, connectionId));
        } catch (error) {
          // The computer reconnects and tries again.
          console.error("link relay connect write failed", deviceId, error);
          socket.close(1011, "Try again.");
          return;
        }
        if (!paired) socket.close(REVOKED_CLOSE_CODE, "This computer is no longer paired.");
      },
      async message(socket: DeviceSocket, message: string | Buffer) {
        const session = socket.data;
        if (typeof message !== "string" || "refused" in session) return;
        try {
          await session.connected;
          await receive(socket, session, message);
        } catch (error) {
          console.error("link relay frame failed", session.deviceId, error);
        }
      },
      async close(socket: DeviceSocket) {
        const session = socket.data;
        if ("refused" in session) return;
        const { deviceId, connectionId } = session;
        for (const [id, entry] of pending) if (entry.socket === socket) finish(id, "The computer disconnected.");
        session.closed = true;
        if (sockets.get(deviceId) === socket) sockets.delete(deviceId);
        try {
          // Only if this connection still holds the device: a newer one, here
          // or on another relay, keeps it connected.
          await run((sql) => disconnectDevice(sql, deviceId, connectionId));
        } catch (error) {
          console.error("link relay disconnect write failed", deviceId, error);
        }
      },
    },
  };
}

/** Serve the relay on `port`. */
export function startRelay(port: number, deps: RelayDeps) {
  const relay = createRelay(deps);
  return Bun.serve<SocketData>({
    port,
    // Tunneled responses can stay silent while a model reasons.
    idleTimeout: 0,
    fetch: relay.fetch,
    websocket: relay.websocket,
  });
}

/** The relay secret from the environment; the relay and the routing service both need it. */
export function relaySecret(env: Record<string, string | undefined> = process.env): string {
  const secret = env.DARI_LINK_RELAY_SECRET?.trim();
  if (!secret) throw new Error("DARI_LINK_RELAY_SECRET is not configured.");
  return secret;
}

// The secret as a Bearer token, or as `x-api-key`, which Anthropic's client sends it as.
function secretMatches(headers: Headers, secret: string): boolean {
  const [scheme, bearer] = (headers.get("authorization") ?? "").split(/\s+/, 2);
  const token = scheme?.toLowerCase() === "bearer" && bearer ? bearer : headers.get("x-api-key");
  if (!token) return false;
  const given = Buffer.from(token);
  const expected = Buffer.from(secret);
  return given.length === expected.length && timingSafeEqual(given, expected);
}

function offline(message: string): Response {
  return Response.json({ error: { message, type: "server_error", code: "link_device_offline" } }, { status: 503 });
}

// A computer's name, which the device percent-encodes so any name fits in a header.
function decodedName(header: string | null): string {
  if (header === null) return "";
  try {
    return decodeURIComponent(header).trim().slice(0, 120);
  } catch {
    return header.trim().slice(0, 120);
  }
}
