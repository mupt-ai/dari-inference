import type { AgentHandler } from "./types.js";

export function defineAgent<TPayload = unknown, TEnv = Record<string, unknown>, TResult = unknown>(
  handler: AgentHandler<TPayload, TEnv, TResult>,
): AgentHandler<TPayload, TEnv, TResult> {
  return handler;
}
