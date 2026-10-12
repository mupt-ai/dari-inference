import { serializeError } from "../utils/errors.js";
import { nowIso } from "../utils/time.js";
import {
  DEFAULT_SANDBOX_INFRASTRUCTURE_RETRY_ATTEMPTS,
  DEFAULT_SANDBOX_INFRASTRUCTURE_RETRY_INITIAL_BACKOFF_MS,
} from "./defaults.js";

export interface SandboxInfrastructureRetryEvent {
  schemaVersion: 1;
  kind: "sandbox_infrastructure_retry";
  operation: string;
  attempt: number;
  maxAttempts: number;
  retrying: boolean;
  createdAt: string;
  delayMs?: number | undefined;
  error: ReturnType<typeof serializeError>;
}

export function isRetryableSandboxInfrastructureError(error: unknown): boolean {
  const message = error instanceof Error ? `${error.name}: ${error.message}` : String(error);
  if (/command exited with code|assertion failed|permission denied|invalid argument|not found/i.test(message)) return false;
  return /TimeoutError|timed out|timeout expired|deadline exceeded|temporarily unavailable|connection reset|ECONNRESET|socket hang up|socket connection was closed unexpectedly|Unexpected end of JSON input|fetch failed|rate limit|resource exhausted|too many requests|unavailable|\bCANCELLED\b|operation was canc(?:eled|elled)|operation was aborted|\b408\b|\b429\b|\b500\b|\b502\b|\b503\b|\b504\b/i.test(
    message,
  );
}

export function sandboxInfrastructureRetryDelayMs(
  attempt: number,
  initialBackoffMs = DEFAULT_SANDBOX_INFRASTRUCTURE_RETRY_INITIAL_BACKOFF_MS,
): number {
  return initialBackoffMs * attempt;
}

export function createSandboxInfrastructureRetryEvent(options: {
  operation: string;
  attempt: number;
  maxAttempts: number;
  retrying: boolean;
  delayMs?: number | undefined;
  error: unknown;
}): SandboxInfrastructureRetryEvent {
  return {
    schemaVersion: 1,
    kind: "sandbox_infrastructure_retry",
    operation: options.operation,
    attempt: options.attempt,
    maxAttempts: options.maxAttempts,
    retrying: options.retrying,
    createdAt: nowIso(),
    ...(options.delayMs === undefined ? {} : { delayMs: options.delayMs }),
    error: serializeError(options.error),
  };
}

export async function sleepSandboxInfrastructureRetry(delayMs: number): Promise<void> {
  if (delayMs <= 0) return;
  await new Promise((resolve) => setTimeout(resolve, delayMs));
}
