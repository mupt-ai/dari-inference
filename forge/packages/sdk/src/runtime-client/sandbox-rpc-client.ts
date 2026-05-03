import { readFile } from "node:fs/promises";
import type { PromptOptions, Sandbox, Step, StepInput } from "@mupt-ai/forge";
import { normalizeStep } from "./normalize.js";
import type { RuntimeClient, RuntimeSession, RuntimeSessionOptions } from "./protocol.js";

const RPC_DIR = ".forge/runtime-rpc";
const SERVER = `${RPC_DIR}/server.mjs`;
const CLIENT = `${RPC_DIR}/client.mjs`;
const IN = `${RPC_DIR}/rpc.in`;
const OUT = `${RPC_DIR}/rpc.out`;
const ERR = `${RPC_DIR}/rpc.err`;
const PID = `${RPC_DIR}/rpc.pid`;

type RpcResponse = { success?: boolean; error?: string; data?: unknown };

export class SandboxRuntimeClient implements RuntimeClient {
  private installed = false;
  private started = false;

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
    if (this.started && await this.isRunning()) return;
    await this.start();
    this.started = true;
  }

  private async install(): Promise<void> {
    await this.sandbox.mkdir(RPC_DIR, { recursive: true });
    await this.sandbox.writeFile(SERVER, await readAsset("server.mjs"));
    await this.sandbox.writeFile(CLIENT, await readAsset("client.mjs"));
  }

  private async start(): Promise<void> {
    await this.sandbox.exec(`rm -f ${q(IN)} ${q(OUT)} ${q(ERR)} ${q(PID)}; : > ${q(IN)}; : > ${q(OUT)}; : > ${q(ERR)}; nohup node ${q(SERVER)} ${q(IN)} ${q(OUT)} </dev/null >> ${q(ERR)} 2>&1 & echo $! > ${q(PID)}; exit 0`, {
      env: { FORGE_RUNTIME_PACKAGE: this.runtimePackage },
    });
    const check = await this.sandbox.exec(`sleep 0.2; kill -0 $(cat ${q(PID)}) 2>/dev/null`);
    if (check.exitCode !== 0) {
      const stderr = await this.sandbox.exists(ERR) ? await this.sandbox.readFile(ERR) : "";
      throw new Error(`Failed to start sandbox runtime RPC server: ${stderr || check.stderr || check.stdout}`);
    }
  }

  private async isRunning(): Promise<boolean> {
    if (!await this.sandbox.exists(PID)) return false;
    const result = await this.sandbox.exec(`kill -0 $(cat ${q(PID)}) 2>/dev/null`);
    return result.exitCode === 0;
  }

  private async request(command: Record<string, unknown>): Promise<unknown> {
    await this.ensureStarted();
    const id = crypto.randomUUID();
    const payload = JSON.stringify({ id, ...command });
    const result = await this.sandbox.exec(`node ${q(CLIENT)} ${q(IN)} ${q(OUT)} ${q(id)}`, { timeoutMs: 180_000, env: { FORGE_RUNTIME_RPC_PAYLOAD: payload } });
    if (result.exitCode !== 0) {
      const serverErr = await this.sandbox.exists(ERR) ? await this.sandbox.readFile(ERR) : "";
      throw new Error(`Sandbox runtime RPC request failed: ${result.stderr || result.stdout || serverErr}`);
    }
    const response = JSON.parse(result.stdout || "{}") as RpcResponse;
    if (response.success === false) throw new Error(response.error || "Sandbox runtime RPC failed");
    return response.data;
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

function q(value: string): string { return `'${value.replaceAll("'", "'\\''")}'`; }
