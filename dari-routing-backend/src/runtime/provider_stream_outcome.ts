import { isRecord } from "@mupt-ai/dari-router/policy-engine";
import type { InteractionOutput } from "../interaction/types";
import { scrubSecrets } from "../telemetry/scrub";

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

export function providerFailureMessage(message: Record<string, unknown>): string {
  const detail = stringValue(message.errorMessage);
  return detail ? scrubSecrets(detail) : "Provider request failed.";
}

function stringValue(value: unknown): string | undefined {
  return typeof value === "string" && value ? value : undefined;
}
