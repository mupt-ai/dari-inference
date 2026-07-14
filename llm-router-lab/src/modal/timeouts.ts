import { DEFAULT_MODAL_CLEANUP_TIMEOUT_MS } from "./defaults.js";

export function normalizeTimeoutMs(value: number, flagName: string): number;
export function normalizeTimeoutMs(value: number | undefined, flagName: string): number | undefined;
export function normalizeTimeoutMs(value: number | undefined, flagName: string): number | undefined {
  if (value === undefined) return undefined;
  if (!Number.isInteger(value) || value <= 0) throw new Error(`--${flagName} must be a positive integer`);
  return value;
}

export function modalCleanupTimeoutMs(operationTimeoutMs: number | undefined): number {
  return operationTimeoutMs === undefined
    ? DEFAULT_MODAL_CLEANUP_TIMEOUT_MS
    : Math.min(operationTimeoutMs, DEFAULT_MODAL_CLEANUP_TIMEOUT_MS);
}
