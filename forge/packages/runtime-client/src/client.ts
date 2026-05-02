import type { PromptOptions, Step, StepInput } from "@mupt-ai/forge";
import { normalizeStep } from "./normalize.js";
import type { RuntimeClient, RuntimeSession, RuntimeSessionOptions } from "./protocol.js";

type RuntimeModule = Record<string, unknown>;

export class SteppableRuntimeClient implements RuntimeClient {
  constructor(private runtimePackage: string) {}

  async createSession(options: RuntimeSessionOptions): Promise<RuntimeSession> {
    const runtime = await this.loadRuntime();
    const sessionId = options.sessionId ?? crypto.randomUUID();
    const factory = runtime.createSteppableSession ?? runtime.createSession ?? runtime.default;
    if (typeof factory !== "function") {
      throw new Error(`Package ${this.runtimePackage} does not expose createSteppableSession/createSession/default`);
    }
    const rawSession = await factory(options);
    return new SteppableRuntimeSession(sessionId, rawSession);
  }

  private async loadRuntime(): Promise<RuntimeModule> {
    try {
      return await import(this.runtimePackage);
    } catch (cause) {
      throw new Error(`Unable to load ${this.runtimePackage}. Install a steppable runtime package before using Forge's runtime client.`, { cause });
    }
  }
}

class SteppableRuntimeSession implements RuntimeSession {
  constructor(public id: string, private raw: unknown) {}

  async prompt(text: string, options?: PromptOptions): Promise<Step> {
    const target = asRecord(this.raw);
    const fn = target.prompt;
    if (typeof fn !== "function") throw new Error("Runtime session does not expose prompt()");
    return normalizeStep(await fn.call(this.raw, text, options), this.id);
  }

  async advance(input: StepInput): Promise<Step> {
    const target = asRecord(this.raw);
    const fn = target.advance;
    if (typeof fn !== "function") throw new Error("Runtime session does not expose advance()");
    return normalizeStep(await fn.call(this.raw, input), this.id);
  }

  async snapshot(): Promise<unknown> {
    const fn = asRecord(this.raw).snapshot;
    return typeof fn === "function" ? fn.call(this.raw) : undefined;
  }

  async restore(snapshot: unknown): Promise<void> {
    const fn = asRecord(this.raw).restore;
    if (typeof fn === "function") await fn.call(this.raw, snapshot);
  }

  async dispose(): Promise<void> {
    const target = asRecord(this.raw);
    const fn = target.dispose ?? target.delete ?? target.close;
    if (typeof fn === "function") await fn.call(this.raw);
  }
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" ? value as Record<string, unknown> : {};
}
