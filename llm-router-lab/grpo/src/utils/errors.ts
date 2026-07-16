import type { SerializedError } from "../types.js";

export function serializeError(error: unknown): SerializedError {
  if (error instanceof Error) {
    const serialized: SerializedError = { message: error.message, name: error.name };
    if (error.stack !== undefined) serialized.stack = error.stack;
    return serialized;
  }
  return { message: typeof error === "string" ? error : JSON.stringify(error) };
}
