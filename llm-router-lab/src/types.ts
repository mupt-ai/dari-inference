import type { SandboxThinkingLevel } from "./agent/thinking.js";

export type JsonPrimitive = string | number | boolean | null;
export type JsonValue = JsonPrimitive | JsonObject | JsonValue[];
export interface JsonObject {
  [key: string]: JsonValue;
}

export interface TaskRef {
  environment: string;
  taskId: string;
  metadata?: JsonObject;
}

export interface ModelRef {
  provider: string;
  model: string;
  thinkingLevel?: SandboxThinkingLevel;
}

export interface SerializedError {
  message: string;
  name?: string;
  stack?: string;
}
