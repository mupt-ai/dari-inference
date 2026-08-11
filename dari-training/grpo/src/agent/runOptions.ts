import { DEFAULT_SANDBOX_OPERATION_TIMEOUT_MS } from "../sandbox/defaults.js";
import { normalizeTimeoutMs } from "../sandbox/timeouts.js";
import type { SandboxRunOptions } from "./types.js";

export function normalizeRunOptions<T extends SandboxRunOptions>(options: T): T {
  return {
    ...options,
    sandbox: {
      ...options.sandbox,
      snapshotTtlMs: options.sandbox.snapshotTtlMs ?? null,
    },
    sandboxOperationTimeoutMs: normalizeTimeoutMs(
      options.sandboxOperationTimeoutMs ?? DEFAULT_SANDBOX_OPERATION_TIMEOUT_MS,
      "sandbox-operation-timeout-ms",
    ),
  };
}
