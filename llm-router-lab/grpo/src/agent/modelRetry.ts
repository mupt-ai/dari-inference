import { serializeError } from "../utils/errors.js";
import { nowIso } from "../utils/time.js";
import type { ModelRef } from "../types.js";
import { DEFAULT_MODEL_CALL_RETRY_INITIAL_BACKOFF_MS } from "./defaults.js";
import type { SandboxModelCallStatus, SandboxModelCallStatusKind, SandboxOneTurnResult } from "./types.js";

export interface ModelCallErrorClassification {
  retryable: boolean;
  message?: string | undefined;
  stopReason?: string | undefined;
}

export interface SandboxModelCallRetryEvent {
  schemaVersion: 1;
  kind: "sandbox_model_call_retry";
  outcome: SandboxModelCallStatusKind;
  attempt: number;
  maxAttempts: number;
  retrying: boolean;
  createdAt: string;
  model: ModelRef;
  delayMs?: number | undefined;
  stopReason?: string | undefined;
  message?: string | undefined;
  eventsPath?: string | undefined;
  tracePath?: string | undefined;
  error?: ReturnType<typeof serializeError> | undefined;
}

export function classifyModelTurnError(turn: SandboxOneTurnResult): ModelCallErrorClassification | undefined {
  if (!turn.hadModelError) return undefined;
  const message = modelErrorMessageFromTurn(turn);
  const classifierText = [turn.stopReason, message].filter(Boolean).join(" ");
  const retryable = isRetryableModelProviderErrorMessage(classifierText) && !(turn.hadToolError && isLikelyToolOrProductError(classifierText));
  return {
    retryable,
    ...(message === undefined ? {} : { message }),
    ...(turn.stopReason === undefined ? {} : { stopReason: turn.stopReason }),
  };
}

export function classifyThrownModelCallError(error: unknown): ModelCallErrorClassification | undefined {
  const message = errorMessage(error);
  if (isLikelyToolOrProductError(message)) return undefined;
  if (isRetryableModelProviderErrorMessage(message)) return { retryable: true, message: sanitizeErrorMessage(message) };
  if (!isLikelyModelProviderError(message)) return undefined;
  return { retryable: false, message: sanitizeErrorMessage(message) };
}

export function modelCallRetryDelayMs(attempt: number, initialBackoffMs = DEFAULT_MODEL_CALL_RETRY_INITIAL_BACKOFF_MS): number {
  return initialBackoffMs * attempt;
}

export async function sleepModelCallRetry(delayMs: number): Promise<void> {
  if (delayMs <= 0) return;
  await new Promise((resolve) => setTimeout(resolve, delayMs));
}

export function createSandboxModelCallRetryEvent(options: {
  outcome: SandboxModelCallStatusKind;
  attempt: number;
  maxAttempts: number;
  retrying: boolean;
  model: ModelRef;
  classification?: ModelCallErrorClassification | undefined;
  delayMs?: number | undefined;
  eventsPath?: string | undefined;
  tracePath?: string | undefined;
  error?: unknown;
}): SandboxModelCallRetryEvent {
  return {
    schemaVersion: 1,
    kind: "sandbox_model_call_retry",
    outcome: options.outcome,
    attempt: options.attempt,
    maxAttempts: options.maxAttempts,
    retrying: options.retrying,
    createdAt: nowIso(),
    model: options.model,
    ...(options.delayMs === undefined ? {} : { delayMs: options.delayMs }),
    ...(options.classification?.stopReason === undefined ? {} : { stopReason: options.classification.stopReason }),
    ...(options.classification?.message === undefined ? {} : { message: options.classification.message }),
    ...(options.eventsPath === undefined ? {} : { eventsPath: options.eventsPath }),
    ...(options.tracePath === undefined ? {} : { tracePath: options.tracePath }),
    ...(options.error === undefined ? {} : { error: serializeError(options.error) }),
  };
}

export function createSandboxModelCallStatus(options: {
  status: SandboxModelCallStatusKind;
  attempts: number;
  maxAttempts: number;
  artifactPath: string;
  classification?: ModelCallErrorClassification | undefined;
}): SandboxModelCallStatus {
  return {
    status: options.status,
    attempts: options.attempts,
    maxAttempts: options.maxAttempts,
    artifactPath: options.artifactPath,
    ...(options.classification?.message === undefined ? {} : { message: options.classification.message }),
  };
}

export function shortModelCallErrorMessage(classification: ModelCallErrorClassification | undefined): string {
  return classification?.message ?? classification?.stopReason ?? "model-provider error";
}

function modelErrorMessageFromTurn(turn: SandboxOneTurnResult): string | undefined {
  const assistant = asRecord(turn.assistantMessage);
  const values = [
    stringField(assistant, "errorMessage"),
    stringField(assistant, "message"),
    nestedStringField(assistant, ["error", "message"]),
    nestedStringField(assistant, ["metadata", "errorMessage"]),
    nestedStringField(assistant, ["metadata", "error", "message"]),
    assistantText(turn.assistantMessage),
  ].filter((value): value is string => value !== undefined && value.trim().length > 0);
  if (values.length === 0) return undefined;
  return sanitizeErrorMessage(values.join(" | "));
}

function assistantText(message: unknown): string | undefined {
  const content = asRecord(message)?.content;
  if (!Array.isArray(content)) return undefined;
  const text = content
    .map((item) => {
      const record = asRecord(item);
      return record?.type === "text" && typeof record.text === "string" ? record.text : undefined;
    })
    .filter((value): value is string => value !== undefined && value.trim().length > 0)
    .join(" ");
  return text.length === 0 ? undefined : text;
}

function isRetryableModelProviderErrorMessage(message: string): boolean {
  return /stream ended without finish[_ -]?reason|missing finish[_ -]?reason|finish_reason|fetch failed|network (?:error|failure)|connection reset|ECONNRESET|socket hang up|ETIMEDOUT|ECONNABORTED|EPIPE|deadline exceeded|timed out|timeout|AbortError|aborted|rate limit|resource exhausted|too many requests|temporarily unavailable|service unavailable|overloaded|unavailable|\b429\b|\b500\b|\b502\b|\b503\b|\b504\b|HTTP(?: status)?\s*(?:429|5\d\d)/i.test(
    message,
  );
}

function isLikelyModelProviderError(message: string): boolean {
  return /model|llm|provider|openai|anthropic|fireworks|gemini|deepseek|together|mistral|api key|context length|token limit|quota|invalid request|unauthorized|\b400\b|\b401\b|\b403\b/i.test(
    message,
  );
}

function isLikelyToolOrProductError(message: string): boolean {
  return /command exited with code|assertion failed|patch failed|test failed|tool command timed out|bash tool|read .*timed out|file .*timed out|directory .*timed out|Path escapes sandbox workdir|Could not find|must be unique|oldText|Cannot edit|Sandbox test/i.test(
    message,
  );
}

function errorMessage(error: unknown): string {
  if (error instanceof Error) {
    const cause = (error as Error & { cause?: unknown }).cause;
    const causeMessage = cause === undefined ? "" : ` caused by ${errorMessage(cause)}`;
    return `${error.name}: ${error.message}${causeMessage}`;
  }
  return typeof error === "string" ? error : JSON.stringify(error);
}

function sanitizeErrorMessage(message: string): string {
  return message
    .replace(/Bearer\s+[A-Za-z0-9._~+/-]+=*/gi, "Bearer [redacted]")
    .replace(/(api[_-]?key\s*[:=]\s*)[^\s,;]+/gi, "$1[redacted]")
    .replace(/sk-[A-Za-z0-9_-]{10,}/g, "[redacted]")
    .slice(0, 1000);
}

function stringField(record: Record<string, unknown> | undefined, field: string): string | undefined {
  const value = record?.[field];
  return typeof value === "string" ? value : undefined;
}

function nestedStringField(record: Record<string, unknown> | undefined, path: string[]): string | undefined {
  let current: unknown = record;
  for (const part of path) {
    current = asRecord(current)?.[part];
  }
  return typeof current === "string" ? current : undefined;
}

function asRecord(value: unknown): Record<string, unknown> | undefined {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : undefined;
}
