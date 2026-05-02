import fs from "node:fs";

const runtimePackage = process.env.FORGE_RUNTIME_PACKAGE;
if (!runtimePackage) {
  console.error("FORGE_RUNTIME_PACKAGE is required");
  process.exit(2);
}
const [requestPath, responsePath] = process.argv.slice(2);
const sessions = new Map();

async function loadRuntime() {
  try {
    return await import(runtimePackage);
  } catch (cause) {
    throw new Error(`Unable to load ${runtimePackage} inside sandbox. Install it in the workspace before running Forge.`, { cause });
  }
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

let offset = 0;
async function poll() {
  const text = fs.existsSync(requestPath) ? fs.readFileSync(requestPath, "utf8") : "";
  if (text.length <= offset) return;
  const chunk = text.slice(offset);
  offset = text.length;
  for (const line of chunk.split(/\r?\n/)) {
    if (!line.trim()) continue;
    let request;
    try {
      request = JSON.parse(line);
      const data = await handle(request);
      fs.appendFileSync(responsePath, JSON.stringify({ id: request.id, success: true, data }) + "\n");
    } catch (error) {
      fs.appendFileSync(responsePath, JSON.stringify({ id: request?.id, success: false, error: error?.stack || String(error) }) + "\n");
    }
  }
}

if (!requestPath || !responsePath) {
  console.error("Usage: server <requests-file> <responses-file>");
  process.exit(2);
}

setInterval(() => {
  poll().catch((error) => console.error(error?.stack || String(error)));
}, 20);
