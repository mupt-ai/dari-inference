import { isRecord } from "@dari/router-core";
import type { InteractionOutput } from "../interaction/types";

export type ProviderStreamOutcome =
  | {
      status: "completed";
      message: Record<string, unknown>;
      output: InteractionOutput;
    }
  | {
      status: "provider_error";
      message: Record<string, unknown>;
    }
  | {
      status: "aborted";
      message: null;
    };

export function isProviderFailureMessage(message: Record<string, unknown>): boolean {
  return message.stopReason === "error" || message.stopReason === "aborted";
}

export function isRetryableProviderFailure(value: unknown): boolean {
  if (isRecord(value)) {
    const code = stringValue(value.code)?.toLowerCase();
    if (
      code &&
      /(?:auth|permission|invalid|context|configuration|unsupported|not_?found)/.test(code)
    ) {
      return false;
    }
    const status = numericStatus(
      value.statusCode ?? value.status_code ?? value.status ?? value.httpStatus,
    );
    if (status === 429 || (status !== null && status >= 500 && status <= 599)) {
      return true;
    }
    if (
      code &&
      /^(429|5\d\d|rate_?limit(?:ed|_exceeded)?|resource_?exhausted|overloaded|unavailable|deadline_?exceeded|timeout|etimedout|econnreset|econnrefused|eai_again|enotfound)$/.test(
        code,
      )
    ) {
      return true;
    }
    if (isRecord(value.error) && isRetryableProviderFailure(value.error)) {
      return true;
    }
  }
  const text = failureText(value).toLowerCase();
  return (
    /(?:^|\D)429(?:\D|$)/.test(text) ||
    /(?:^|\D)5\d\d(?:\D|$)/.test(text) ||
    /rate.?limit|too many requests|timed?\s*out|timeout|deadline exceeded|resource exhausted|overloaded|temporar(?:ily|y) unavailable|service unavailable|connection reset|connection error|socket hang up|fetch failed|network error|econnreset|econnrefused|etimedout|eai_again|stream ended without (?:a )?(?:terminal|completion|finish)|transient (?:soft )?(?:provider )?failure/.test(
      text,
    )
  );
}

export function providerFailureFromEvent(event: Record<string, unknown>): Record<string, unknown> {
  if (isRecord(event.error)) {
    return isProviderFailureMessage(event.error)
      ? event.error
      : providerFailure(
          stringValue(event.error.errorMessage) ?? stringValue(event.error.message) ?? "Provider request failed."
        );
  }
  return providerFailure(
    stringValue(event.error) ?? stringValue(event.errorMessage) ?? stringValue(event.message) ?? "Provider request failed."
  );
}

export function providerFailureFromCaught(error: unknown): Record<string, unknown> {
  const failure = providerFailure(caughtErrorMessage(error));
  if (!isRecord(error)) return failure;
  for (const key of ["statusCode", "status_code", "status", "httpStatus", "code", "error"]) {
    if (error[key] !== undefined) failure[key] = error[key];
  }
  return failure;
}

function caughtErrorMessage(error: unknown): string {
  if (error instanceof Error) return error.message;
  if (typeof error === "string") return error;
  return "Provider request failed.";
}

export function providerFailure(message: string): Record<string, unknown> {
  return { stopReason: "error", errorMessage: message, content: [] };
}

function stringValue(value: unknown): string | undefined {
  return typeof value === "string" && value ? value : undefined;
}

function numericStatus(value: unknown): number | null {
  if (typeof value === "number" && Number.isInteger(value)) return value;
  if (typeof value === "string" && /^\d{3}$/.test(value)) return Number(value);
  return null;
}

function failureText(value: unknown): string {
  if (value instanceof Error) return `${value.name} ${value.message}`;
  if (typeof value === "string") return value;
  if (!isRecord(value)) return "";
  return [
    value.errorMessage,
    value.message,
    value.error,
    value.code,
    value.status,
    value.statusCode,
  ]
    .flatMap((item) => {
      if (typeof item === "string" || typeof item === "number") {
        return [String(item)];
      }
      return isRecord(item) ? [failureText(item)] : [];
    })
    .join(" ");
}
