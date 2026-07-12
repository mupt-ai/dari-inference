import type { InteractionOutput } from "../interaction/types";
import { isRecord } from "../types";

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
  const message = error instanceof Error ? error.message : typeof error === "string" ? error : "Provider request failed.";
  return providerFailure(message);
}

export function providerFailure(message: string): Record<string, unknown> {
  return { stopReason: "error", errorMessage: message, content: [] };
}

function stringValue(value: unknown): string | undefined {
  return typeof value === "string" && value ? value : undefined;
}
