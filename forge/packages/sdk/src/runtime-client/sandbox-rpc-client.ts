import { readFile } from "node:fs/promises";
import { createServer } from "node:net";
import type { PromptOptions, Sandbox, Step, StepInput } from "@mupt-ai/forge";
import { normalizeStep } from "./normalize.js";
import type { RuntimeClient, RuntimeSession, RuntimeSessionOptions } from "./protocol.js";

const RPC_DIR = ".forge/runtime-rpc";
const SERVER = `${RPC_DIR}/server.mjs`;
const ERR = `${RPC_DIR}/rpc.err`;
const PID = `${RPC_DIR}/rpc.pid`;

const REQUEST_TIMEOUT_MS = 180_000;

type RpcResponse = { success?: boolean; error?: string; data?: unknown };

export class SandboxRuntimeClient implements RuntimeClient {
  private installed = false;
  private started = false;
  private port: number | undefined;

  constructor(private sandbox: Sandbox, private runtimePackage: string) {}

  async createSession(options: RuntimeSessionOptions): Promise<RuntimeSession> {
    await this.ensureStarted();
    const sessionId = options.sessionId ?? crypto.randomUUID();
    await this.request({ type: "createSession", sessionId, options: { ...options, sessionId } });
    return new SandboxRuntimeSession(sessionId, (command) => this.request(command));
  }

  private async ensureStarted(): Promise<void> {
    if (!this.installed) {
      await this.install();
      this.installed = true;
    }
    if (this.started && await this.isRunning() && await this.isHealthy()) return;
    await this.start();
    this.started = true;
  }

  private async install(): Promise<void> {
    await this.sandbox.mkdir(RPC_DIR, { recursive: true });
    await this.sandbox.writeFile(SERVER, await readAsset("server.mjs"));
  }

  private async start(): Promise<void> {
    this.port = await getFreePort();
    await this.sandbox.exec(`if [ -f ${q(PID)} ]; then kill $(cat ${q(PID)}) 2>/dev/null || true; fi; rm -f ${q(ERR)} ${q(PID)}; : > ${q(ERR)}; nohup node ${q(SERVER)} </dev/null >> ${q(ERR)} 2>&1 & echo $! > ${q(PID)}; exit 0`, {
      env: { FORGE_RUNTIME_PACKAGE: this.runtimePackage, PORT: String(this.port) },
    });
    const check = await this.sandbox.exec(`sleep 0.2; kill -0 $(cat ${q(PID)}) 2>/dev/null`);
    if (check.exitCode !== 0) {
      const stderr = await this.sandbox.exists(ERR) ? await this.sandbox.readFile(ERR) : "";
      throw new Error(`Failed to start sandbox runtime HTTP server: ${stderr || check.stderr || check.stdout}`);
    }
    await this.waitForHealth();
  }

  private async isRunning(): Promise<boolean> {
    if (!await this.sandbox.exists(PID)) return false;
    const result = await this.sandbox.exec(`kill -0 $(cat ${q(PID)}) 2>/dev/null`);
    return result.exitCode === 0;
  }

  private async isHealthy(): Promise<boolean> {
    if (!this.port) return false;
    try {
      const response = await fetch(`${this.baseUrl()}/health`, { signal: AbortSignal.timeout(1_000) });
      return response.ok;
    } catch {
      return false;
    }
  }

  private async waitForHealth(): Promise<void> {
    const deadline = Date.now() + 5_000;
    while (Date.now() < deadline) {
      if (await this.isHealthy()) return;
      await new Promise((resolve) => setTimeout(resolve, 50));
    }
    const stderr = await this.sandbox.exists(ERR) ? await this.sandbox.readFile(ERR) : "";
    throw new Error(`Sandbox runtime HTTP server did not become healthy: ${stderr}`);
  }

  private async request(command: Record<string, unknown>): Promise<unknown> {
    await this.ensureStarted();
    const response = await fetch(`${this.baseUrl()}/rpc`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(command),
      signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
    });
    const text = await response.text();
    if (!response.ok) throw new Error(`Sandbox runtime HTTP request failed (${response.status}): ${text}`);
    const decoded = JSON.parse(text || "{}") as RpcResponse;
    if (decoded.success === false) throw new Error(decoded.error || "Sandbox runtime HTTP request failed");
    return decoded.data;
  }

  private baseUrl(): string {
    if (!this.port) throw new Error("Sandbox runtime HTTP server has not started");
    return `http://127.0.0.1:${this.port}`;
  }
}

class SandboxRuntimeSession implements RuntimeSession {
  constructor(public id: string, private request: (command: Record<string, unknown>) => Promise<unknown>) {}

  async prompt(text: string, options?: PromptOptions): Promise<Step> {
    return normalizeStep(await this.request({ type: "prompt", sessionId: this.id, text, options }), this.id);
  }

  async advance(input: StepInput): Promise<Step> {
    return normalizeStep(await this.request({ type: "advance", sessionId: this.id, input }), this.id);
  }

  snapshot(): Promise<unknown> { return this.request({ type: "snapshot", sessionId: this.id }); }

  async restore(snapshot: unknown): Promise<void> { await this.request({ type: "restore", sessionId: this.id, snapshot }); }

  async dispose(): Promise<void> { await this.request({ type: "dispose", sessionId: this.id }); }
}

async function readAsset(name: string): Promise<string> {
  try {
    return await readFile(new URL(`./runtime-assets/${name}`, import.meta.url), "utf8");
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
    return readFile(new URL(`../../src/runtime-client/runtime-assets/${name}`, import.meta.url), "utf8");
  }
}

function getFreePort(): Promise<number> {
  return new Promise((resolve, reject) => {
    const server = createServer();
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      server.close(() => {
        if (address && typeof address === "object") resolve(address.port);
        else reject(new Error("Unable to allocate a runtime HTTP port"));
      });
    });
    server.on("error", reject);
  });
}

function q(value: string): string { return `'${value.replaceAll("'", "'\\''")}'`; }
