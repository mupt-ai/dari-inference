import {
  assertAnonymizableSelectorInput,
  decodeUntrustedSelectorRequest,
  isRecord,
  selectorSafeMessages,
  type ChatCompletionRequest,
  type RoutingDecision,
  type SelectorInput,
} from "@mupt-ai/dari-router/policy-engine";
import { randomUUID } from "node:crypto";

import { bearerToken } from "@mupt-ai/dari-gateway/http/auth";
import { errorResponse, HttpError } from "@mupt-ai/dari-gateway/http/errors";
import { captureRequestError } from "../observability/sentry";
import { internalBackendFetch } from "../platform/internal_backend";
import type { SelectorBackend, SelectorRun } from "@mupt-ai/dari-gateway/strategies/routing";
import { creditExhaustedError, reportRoutingUsage } from "@mupt-ai/dari-gateway/telemetry/usage";
import { trackBackgroundTelemetry } from "@mupt-ai/dari-gateway/telemetry/background";
import { parseJsonRequest } from "@mupt-ai/dari-gateway/ingress/json";

const AUTO_ROUTER_MODEL = "dari/auto-router";
const AUTO_ROUTER_PROVIDER = "dari";
// One selection is one routing decision, priced like a managed-router decision.
const AUTO_ROUTER_COST_PER_CALL_USD = 0.01;

export async function handleAutoRouterSelect(
  request: Request,
  selectorBackend: SelectorBackend,
): Promise<Response> {
  const requestId = randomUUID();
  let organizationId: string | undefined;
  try {
    const authorization = await authorizeAutoRouter(bearerToken(request.headers));
    organizationId = authorization.organization_id;
    // The Auto Router endpoint is selection itself.
    if (!authorization.autorouting_enabled) {
      throw new HttpError(
        402,
        "The Auto Router API requires the Autorouting plan. Subscribe at https://app.dari.dev/usage.",
        "autorouting_plan_required",
      );
    }
    // Each selection here is billed, whichever key later serves it.
    if (authorization.credit_exhausted) throw creditExhaustedError();

    const payload = await parseJsonRequest<ChatCompletionRequest>(request);
    const { candidates, previousDecision, selectorInput } = decodeUntrustedSelectorRequest(payload);

    // No server-side context-window sizing: imported_evals arrive
    // pre-formatted, so the input cannot be rebuilt through buildSizedSelectorRequest.
    const safeMessages = selectorSafeMessages(selectorInput.messages);
    const preparedMessages = selectorBackend.prepareMessages?.(safeMessages) ?? safeMessages;
    const preparedSelectorInput: SelectorInput = { ...selectorInput, messages: preparedMessages };
    assertAnonymizableSelectorInput(preparedSelectorInput, candidates);

    const startedAt = Date.now();

    const run: SelectorRun = await selectorBackend.select({
      messages: preparedMessages,
      candidates,
      ...(previousDecision !== undefined ? { previousDecision } : {}),
      selectorModel: selectorBackend.selectorModel,
      selectorInput: preparedSelectorInput,
      selectorRequest: payload,
      startedAt,
    });

    trackBackgroundTelemetry(
      billAutoRouterCall(organizationId, startedAt, requestId),
    );
    return responseWithRequestId(
      new Response(decisionToResponseText(run.decision, run.outputText), {
        headers: { "content-type": "text/plain; charset=utf-8" },
      }),
      requestId,
    );
  } catch (error) {
    const response = errorResponse(error);
    captureRequestError(error, {
      request,
      routerId: "auto-router",
      sourceProtocol: "openai_chat",
      status: response.status,
      ...(organizationId !== undefined ? { organizationId } : {}),
    });
    return responseWithRequestId(response, requestId);
  }
}

interface AutoRouterAuthorization {
  organization_id: string;
  autorouting_enabled: boolean;
  credit_exhausted: boolean;
}

/**
 * Authenticate the key and read the org's entitlements. Selection runs no
 * model on the caller's credentials, so this never resolves a router: a
 * default router whose subscription is unavailable must not block selection.
 */
async function authorizeAutoRouter(apiKey: string): Promise<AutoRouterAuthorization> {
  let response: Response;
  try {
    response = await internalBackendFetch("/internal/routing/auto-router/authorize", { api_key: apiKey });
  } catch (error) {
    if (error instanceof HttpError) throw error;
    throw new HttpError(502, "Auto Router authorization failed.", "routing_key_resolution_failed");
  }
  if (response.status === 401) {
    throw new HttpError(401, "Missing or invalid API key.", "routing_key_resolution_failed");
  }
  const body: unknown = response.ok ? await response.json().catch(() => null) : null;
  if (
    !isRecord(body)
    || typeof body.organization_id !== "string"
    || typeof body.autorouting_enabled !== "boolean"
    || typeof body.credit_exhausted !== "boolean"
  ) {
    throw new HttpError(502, "Auto Router authorization failed.", "routing_key_resolution_failed");
  }
  return body as unknown as AutoRouterAuthorization;
}

function decisionToResponseText(
  decision: RoutingDecision,
  outputText: string | undefined,
): string {
  const thinking = extractThinking(outputText);
  const response: Record<string, unknown> = {
    selected_model: decision.selectedModel,
    reasoning_effort: decision.reasoningEffort,
    reason: decision.reason,
  };
  if (decision.leaseTurnsRemaining !== undefined) {
    response.lease_turns_remaining = decision.leaseTurnsRemaining;
  }
  if (thinking !== undefined) {
    response.thinking = thinking;
  }
  return JSON.stringify(response);
}

function extractThinking(outputText: string | undefined): string | undefined {
  if (outputText === undefined || outputText === "") return undefined;
  return outputText.match(/^<think>([\s\S]*?)<\/think>/)?.[1];
}

async function billAutoRouterCall(
  organizationId: string,
  startedAt: number,
  requestId: string,
): Promise<void> {
  await reportRoutingUsage(
    {
      organizationId,
      routerId: "auto-router",
      provider: AUTO_ROUTER_PROVIDER,
      model: AUTO_ROUTER_MODEL,
      tags: {},
      startedAt: new Date(startedAt),
    },
    {
      responseId: `auto-router-${requestId}`,
      usage: {
        input: 0,
        output: 0,
        cost: { total: AUTO_ROUTER_COST_PER_CALL_USD },
      },
    },
  );
}

function responseWithRequestId(response: Response, requestId: string): Response {
  response.headers.set("X-Request-Id", requestId);
  return response;
}
