import { DEFAULT_SANDBOX_CLEANUP_TIMEOUT_MS } from "./defaults.js";

export { DEFAULT_SANDBOX_CLEANUP_TIMEOUT_MS, DEFAULT_SANDBOX_OPERATION_TIMEOUT_MS } from "./defaults.js";

export function normalizeTimeoutMs(value: number, flagName: string): number;
export function normalizeTimeoutMs(value: number | undefined, flagName: string): number | undefined;
export function normalizeTimeoutMs(value: number | undefined, flagName: string): number | undefined {
  if (value === undefined) return undefined;
  if (!Number.isInteger(value) || value <= 0) throw new Error(`--${flagName} must be a positive integer`);
  return value;
}

export function sandboxCleanupTimeoutMs(operationTimeoutMs: number | undefined): number {
  return operationTimeoutMs === undefined
    ? DEFAULT_SANDBOX_CLEANUP_TIMEOUT_MS
    : Math.min(operationTimeoutMs, DEFAULT_SANDBOX_CLEANUP_TIMEOUT_MS);
}
