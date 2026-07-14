import type { SandboxRunOptions, SandboxRunProgressEvent } from "./types.js";

export async function emitProgress(options: SandboxRunOptions, event: SandboxRunProgressEvent): Promise<void> {
  try {
    await options.onProgress?.(event);
  } catch {
    // Progress callbacks must not affect collection artifacts or sandbox cleanup.
  }
}

export function shortErrorMessage(error: unknown): string {
  const message = error instanceof Error ? error.message : String(error);
  return message.split(/\r?\n/).find((line) => line.trim().length > 0)?.trim() ?? "unknown error";
}
