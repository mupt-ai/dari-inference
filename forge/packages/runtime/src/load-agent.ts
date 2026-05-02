import path from "node:path";
import { pathToFileURL } from "node:url";
import type { AgentHandler } from "@mupt-ai/forge";
import type { Runner } from "@mupt-ai/forge-runners";
import { createRuntimeContext } from "./context.js";

export type Invocation<TPayload = unknown, TEnv = Record<string, unknown>> = {
  id?: string;
  payload: TPayload;
  env?: TEnv;
};

export type LoadAgentOptions = {
  entrypoint: string;
  runner: Runner;
};

export async function loadAgent<TPayload = unknown, TEnv = Record<string, unknown>>(entrypoint: string): Promise<AgentHandler<TPayload, TEnv>> {
  const url = pathToFileURL(path.resolve(entrypoint)).href;
  const mod = await import(url) as { default?: unknown };
  if (typeof mod.default !== "function") throw new Error(`Forge agent ${entrypoint} must default-export defineAgent(handler)`);
  return mod.default as AgentHandler<TPayload, TEnv>;
}

export async function invokeAgent<TPayload = unknown, TEnv = Record<string, unknown>>(
  options: LoadAgentOptions,
  invocation: Invocation<TPayload, TEnv>,
): Promise<unknown> {
  const handler = await loadAgent<TPayload, TEnv>(options.entrypoint);
  const context = createRuntimeContext({
    id: invocation.id ?? crypto.randomUUID(),
    payload: invocation.payload,
    env: (invocation.env ?? {}) as TEnv,
    runner: options.runner,
  });
  return handler(context);
}
