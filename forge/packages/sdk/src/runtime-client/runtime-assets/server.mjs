import http from "node:http";

const runtimePackage = process.env.FORGE_RUNTIME_PACKAGE;
const port = Number(process.env.PORT || 0);

if (!runtimePackage) {
  console.error("FORGE_RUNTIME_PACKAGE is required");
  process.exit(2);
}
if (!port) {
  console.error("PORT is required");
  process.exit(2);
}

const sessions = new Map();
let runtimePromise;

async function loadRuntime() {
  runtimePromise ??= import(runtimePackage).catch((cause) => {
    throw new Error(`Unable to load ${runtimePackage} inside sandbox. Install it in the workspace before running Forge.`, { cause });
  });
  return runtimePromise;
}

async function createSession(request) {
  const runtime = await loadRuntime();
  const factory = runtime.createSteppableSession ?? runtime.createSession ?? runtime.default;
  if (typeof factory !== "function") throw new Error(`Package ${runtimePackage} does not expose createSteppableSession/createSession/default`);
  const raw = await factory(request.options ?? {});
  sessions.set(request.sessionId, raw);
  return { id: request.sessionId };
}

function session(id) {
  const raw = sessions.get(id);
  if (!raw) throw new Error(`Unknown Pi session ${id}`);
  return raw;
}

async function handle(request) {
  if (request.type === "createSession") return createSession(request);
  const raw = session(request.sessionId);
  if (request.type === "prompt") return raw.prompt(request.text, request.options);
  if (request.type === "advance") return raw.advance(request.input);
  if (request.type === "snapshot") return typeof raw.snapshot === "function" ? raw.snapshot() : undefined;
  if (request.type === "restore") {
    if (typeof raw.restore === "function") await raw.restore(request.snapshot);
    return { restored: true };
  }
  if (request.type === "dispose") {
    const fn = raw.dispose ?? raw.delete ?? raw.close;
    if (typeof fn === "function") await fn.call(raw);
    sessions.delete(request.sessionId);
    return { disposed: true };
  }
  throw new Error(`Unsupported RPC request type ${request.type}`);
}

async function readJson(req) {
  const chunks = [];
  for await (const chunk of req) chunks.push(chunk);
  const text = Buffer.concat(chunks).toString("utf8");
  return text ? JSON.parse(text) : {};
}

function send(res, status, payload) {
  res.writeHead(status, { "content-type": "application/json" });
  res.end(JSON.stringify(payload));
}

const server = http.createServer(async (req, res) => {
  try {
    if (req.method === "GET" && req.url === "/health") {
      send(res, 200, { ok: true });
      return;
    }
    if (req.method === "POST" && req.url === "/rpc") {
      const request = await readJson(req);
      const data = await handle(request);
      send(res, 200, { success: true, data });
      return;
    }
    send(res, 404, { success: false, error: "not found" });
  } catch (error) {
    send(res, 500, { success: false, error: error?.stack || String(error) });
  }
});

server.listen(port, "127.0.0.1", () => {
  console.error(`Forge runtime HTTP server listening on 127.0.0.1:${port}`);
});

process.on("SIGTERM", () => server.close(() => process.exit(0)));
process.on("SIGINT", () => server.close(() => process.exit(0)));
