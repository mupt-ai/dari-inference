import { isRecord } from "@mupt-ai/dari-router/policy-engine";

import { providerFailureMessage } from "../runtime/provider_stream_outcome";
import type { ProviderKeySource } from "../types";
import type { CapturedProviderResponse } from "./response_capture";

export type SubscriptionOAuthProvider = "anthropic_claude_code" | "openai_codex";

export type SubscriptionUsageLimit = {
  oauthProvider: SubscriptionOAuthProvider;
  resetsAt: Date;
  reason: string;
};

// Neither provider guarantees a reset time on every usage-limit response.
// Without one, hold the subscription out for an hour rather than hammering an
// exhausted plan on every request.
export const DEFAULT_USAGE_LIMIT_WINDOW_MS = 60 * 60 * 1000;

const FAILURE_MARKER = "subscription_usage_limit";

const SUBSCRIPTION_LABEL: Record<SubscriptionOAuthProvider, string> = {
  anthropic_claude_code: "Claude Code",
  openai_codex: "ChatGPT",
};

export function subscriptionOAuthProviderFor(
  provider: string,
  keySource: ProviderKeySource,
): SubscriptionOAuthProvider | null {
  if (keySource !== "subscription") return null;
  if (provider === "anthropic") return "anthropic_claude_code";
  if (provider === "openai" || provider === "openai-codex") return "openai_codex";
  return null;
}

/**
 * Recognize a personal subscription that has run out of quota. Claude Code
 * answers 429 with the unified rate-limit headers; the ChatGPT backend answers
 * 429 with a structured `error.code` and `resets_at`. The Codex WebSocket
 * transport bypasses fetch, so its usage-limit error only survives as message
 * text and is matched there without a reset time.
 */
export function detectSubscriptionUsageLimit(args: {
  provider: string;
  keySource: ProviderKeySource;
  captured: CapturedProviderResponse | undefined;
  failure: Record<string, unknown>;
  now?: Date;
}): SubscriptionUsageLimit | null {
  const oauthProvider = subscriptionOAuthProviderFor(args.provider, args.keySource);
  if (oauthProvider === null) return null;
  const now = args.now ?? new Date();
  if (oauthProvider === "anthropic_claude_code") {
    return anthropicUsageLimit(args.captured, now);
  }
  return codexUsageLimit(args.captured, providerFailureMessage(args.failure), now);
}

function anthropicUsageLimit(
  captured: CapturedProviderResponse | undefined,
  now: Date,
): SubscriptionUsageLimit | null {
  if (captured === undefined || captured.status !== 429) return null;
  const status = captured.headers.get("anthropic-ratelimit-unified-status");
  const overageStatus = captured.headers.get("anthropic-ratelimit-unified-overage-status");
  // A plain per-minute rate limit is transient; only a rejected unified
  // window means the plan itself is exhausted.
  if (status !== "rejected" || (overageStatus !== null && overageStatus !== "rejected")) {
    return null;
  }
  const claim = captured.headers.get("anthropic-ratelimit-unified-representative-claim");
  return {
    oauthProvider: "anthropic_claude_code",
    resetsAt: resetFromUnixSeconds(captured.headers.get("anthropic-ratelimit-unified-reset"), now),
    reason: claim ? `Claude Code ${claim.replaceAll("_", " ")} usage limit reached.` : "Claude Code usage limit reached.",
  };
}

const CODEX_LIMIT_CODES = new Set(["usage_limit_reached", "usage_not_included"]);
const CODEX_LIMIT_MESSAGE = /usage_limit_reached|usage_not_included|hit your ChatGPT usage limit|the usage limit has been reached/i;

function codexUsageLimit(
  captured: CapturedProviderResponse | undefined,
  failureMessage: string,
  now: Date,
): SubscriptionUsageLimit | null {
  if (captured !== undefined && captured.status === 429) {
    const error = codexErrorBody(captured.bodyText);
    const code = typeof error?.code === "string" ? error.code : "";
    if (error !== null && (CODEX_LIMIT_CODES.has(code) || failureMessage.match(CODEX_LIMIT_MESSAGE))) {
      const plan = typeof error.plan_type === "string" ? ` (${error.plan_type.toLowerCase()} plan)` : "";
      return {
        oauthProvider: "openai_codex",
        resetsAt: resetFromUnixSeconds(error.resets_at, now),
        reason: `ChatGPT usage limit reached${plan}.`,
      };
    }
    return null;
  }
  if (!CODEX_LIMIT_MESSAGE.test(failureMessage)) return null;
  return {
    oauthProvider: "openai_codex",
    resetsAt: new Date(now.getTime() + DEFAULT_USAGE_LIMIT_WINDOW_MS),
    reason: "ChatGPT usage limit reached.",
  };
}

function codexErrorBody(bodyText: string): Record<string, unknown> | null {
  try {
    const parsed: unknown = JSON.parse(bodyText);
    return isRecord(parsed) && isRecord(parsed.error) ? parsed.error : null;
  } catch {
    return null;
  }
}

function resetFromUnixSeconds(value: unknown, now: Date): Date {
  const seconds = typeof value === "number" ? value : typeof value === "string" ? Number(value) : NaN;
  if (Number.isFinite(seconds) && seconds * 1000 > now.getTime()) {
    return new Date(seconds * 1000);
  }
  return new Date(now.getTime() + DEFAULT_USAGE_LIMIT_WINDOW_MS);
}

/** Tag a provider failure so telemetry and the terminal error know why. */
export function failureWithSubscriptionUsageLimit(
  failure: Record<string, unknown>,
  limit: SubscriptionUsageLimit,
): Record<string, unknown> {
  return {
    ...failure,
    [FAILURE_MARKER]: {
      oauth_provider: limit.oauthProvider,
      resets_at: limit.resetsAt.toISOString(),
      reason: limit.reason,
    },
  };
}

export function subscriptionUsageLimitFromFailure(
  failure: Record<string, unknown>,
): SubscriptionUsageLimit | null {
  const marker = failure[FAILURE_MARKER];
  if (!isRecord(marker)) return null;
  const oauthProvider = marker.oauth_provider;
  const resetsAt = typeof marker.resets_at === "string" ? new Date(marker.resets_at) : null;
  if (
    (oauthProvider !== "anthropic_claude_code" && oauthProvider !== "openai_codex")
    || resetsAt === null || Number.isNaN(resetsAt.getTime())
  ) {
    return null;
  }
  return {
    oauthProvider,
    resetsAt,
    reason: typeof marker.reason === "string" ? marker.reason : "Subscription usage limit reached.",
  };
}

export function subscriptionUsageLimitMessage(limit: SubscriptionUsageLimit): string {
  return `Your ${SUBSCRIPTION_LABEL[limit.oauthProvider]} subscription usage limit is reached. `
    + `It resets at ${limit.resetsAt.toISOString()}. `
    + "Mark it available early at https://app.dari.dev/credentials.";
}

export function retryAfterSeconds(limit: SubscriptionUsageLimit, now = new Date()): number {
  return Math.max(0, Math.ceil((limit.resetsAt.getTime() - now.getTime()) / 1000));
}
