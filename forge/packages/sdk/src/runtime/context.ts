import type { AgentContext, AgentInit } from "@mupt-ai/forge";
import { createForgeAgent, type Runner } from "@mupt-ai/forge/runners";

export type RuntimeContextOptions<TPayload = unknown, TEnv = Record<string, unknown>> = {
  id: string;
  payload: TPayload;
  env: TEnv;
  runner: Runner;
};

export function createRuntimeContext<TPayload = unknown, TEnv = Record<string, unknown>>(
  options: RuntimeContextOptions<TPayload, TEnv>,
): AgentContext<TPayload, TEnv> {
  return {
    id: options.id,
    payload: options.payload,
    env: options.env,
    init: (initOptions: AgentInit = {}) => createForgeAgent(initOptions, options.runner),
  };
}
