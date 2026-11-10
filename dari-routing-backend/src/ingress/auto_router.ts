import {
  assertAnonymizableSelectorInput,
  decodeUntrustedSelectorRequest,
  selectorSafeMessages,
  type ChatCompletionRequest,
  type RoutingDecision,
  type SelectorInput,
} from "@mupt-ai/dari-router/policy-engine";
import { randomUUID } from "node:crypto";

import { bearerToken } from "@mupt-ai/dari-gateway/http/auth";
import { errorResponse, HttpError } from "@mupt-ai/dari-gateway/http/errors";
import { captureRequestError } from "../observability/sentry";
import { resolveRouter } from "@mupt-ai/dari-gateway/strategies/routing";
import type { SelectorBackend, SelectorRun } from "@mupt-ai/dari-gateway/strategies/routing";
import { assertAutoroutingAllowed, creditExhaustedError, reportRoutingUsage } from "@mupt-ai/dari-gateway/telemetry/usage";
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
    const apiKey = bearerToken(request.headers);
    const credentials = await resolveRouter({ routerId: "default", apiKey });
    organizationId = credentials.organization_id;
    // The Auto Router endpoint is selection itself.
    assertAutoroutingAllowed(credentials, true);
    // Each selection here is billed, whichever key later serves it.
    if (credentials.credit_exhausted) throw creditExhaustedError();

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
