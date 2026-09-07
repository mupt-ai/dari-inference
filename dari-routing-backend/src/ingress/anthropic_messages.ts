import { anthropicMessagesResponse } from "../protocol/output/anthropic_messages";
import { anthropicMessagesSseStream } from "../protocol/output/anthropic_messages_stream";
import { anthropicToken } from "../http/auth";
import { HttpError } from "../http/errors";
import { captureRequestError } from "../observability/sentry";
import { anthropicMessagesToInteraction } from "../protocol/input/anthropic_messages";
import { handleRoutedCompletion } from "../runtime/routed_completion";
import type { SelectorBackends } from "../strategies/routing";
import { claudeCodeRequestPurpose } from "./claude_code/request_purpose";
import {
  claudeCodeConversationIdentity,
} from "../runtime/harness_identity";
import { parseJsonRequest } from "./json";

type AnthropicErrorType =
  | "authentication_error"
  | "permission_error"
  | "not_found_error"
  | "rate_limit_error"
  | "api_error"
  | "invalid_request_error";

const LEGACY_CLAUDE_CODE_BETA = "claude-code-20250219";

export async function handleAnthropicMessages(
  request: Request,
  routerId: string,
  selectorBackends: SelectorBackends,
): Promise<Response> {
  try {
    const apiKey = anthropicToken(request.headers);
    const rawPayload = await parseJsonRequest<Record<string, unknown>>(request);
    const interaction = anthropicMessagesToInteraction(rawPayload);
    const isClaudeCode = isClaudeCodeRequest(request.headers);
    const requestPurpose = isClaudeCode
      ? claudeCodeRequestPurpose(rawPayload)
      : undefined;
    const payload = requestPurpose === undefined
      ? interaction
      : { ...interaction, requestPurpose };
    return await handleRoutedCompletion({
      request,
      routerId,
      apiKey,
      payload,
      responseBody: anthropicMessagesResponse,
      streamBody: anthropicMessagesSseStream,
      errorResponse: anthropicErrorResponse,
      selectorBackends,
      clientHarness: isClaudeCode ? "claude_code" : undefined,
      harnessConversationIdentity: isClaudeCode
        ? claudeCodeConversationIdentity(
            request.headers,
            payload.promptCacheKey,
          )
        : undefined,
    });
  } catch (error) {
    const response = anthropicErrorResponse(error);
    captureRequestError(error, {
      request,
      routerId,
      sourceProtocol: "anthropic_messages",
      status: response.status,
    });
    return response;
  }
}

function isClaudeCodeRequest(headers: Headers): boolean {
  const userAgent = headers.get("user-agent")?.trim().toLowerCase() ?? "";
  const app = headers.get("x-app")?.trim().toLowerCase();
  const betas = new Set(
    (headers.get("anthropic-beta") ?? "")
      .split(",")
      .map((value) => value.trim().toLowerCase())
      .filter(Boolean),
  );
  return (
    userAgent.startsWith("claude-cli/") &&
    app === "cli" &&
    (
      Boolean(headers.get("x-claude-code-session-id")?.trim()) ||
      betas.has(LEGACY_CLAUDE_CODE_BETA)
    )
  );
}

export function anthropicErrorResponse(error: unknown): Response {
  const status = error instanceof HttpError ? error.status : 500;
  const message =
    error instanceof Error ? error.message : "Internal server error";
  return Response.json(
    {
      type: "error",
      error: {
        type: anthropicErrorType(status),
        message,
        ...(error instanceof HttpError &&
            (error.action !== undefined ||
              error.code === "personal_subscription_unavailable")
          ? { code: error.code }
          : {}),
        ...(error instanceof HttpError && error.action
          ? { action: error.action }
          : {}),
        ...(error instanceof HttpError && error.retryAfterSeconds !== undefined
          ? { retry_after_seconds: error.retryAfterSeconds }
          : {}),
      },
    },
    { status },
  );
}

function anthropicErrorType(status: number): AnthropicErrorType {
  switch (status) {
    case 401:
      return "authentication_error";
    case 403:
      return "permission_error";
    case 404:
      return "not_found_error";
    case 429:
      return "rate_limit_error";
    default:
      return status >= 500 ? "api_error" : "invalid_request_error";
  }
}
