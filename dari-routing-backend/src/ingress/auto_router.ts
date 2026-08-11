import {
  assertAnonymizableSelectorInput,
  decodeUntrustedSelectorRequest,
  selectorSafeMessages,
  type ChatCompletionRequest,
  type RoutingDecision,
  type SelectorInput,
} from "@mupt-ai/dari-router/policy-engine";
import { randomUUID } from "node:crypto";

import { bearerToken, resolveArgs } from "../http/auth";
import { errorResponse } from "../http/errors";
import { captureRequestError } from "../observability/sentry";
import { resolveRouter } from "../strategies/routing";
import type { SelectorBackends, SelectorRun } from "../strategies/routing";
import { assertOrgCreditsForSelectionFee, reportRoutingUsage } from "../telemetry/usage";
import { trackBackgroundTelemetry } from "../telemetry/background";
import { parseJsonRequest } from "./json";

const AUTO_ROUTER_MODEL = "dari/auto-router";
const AUTO_ROUTER_PROVIDER = "dari";
const AUTO_ROUTER_COST_PER_CALL_USD = 0.001;

export async function handleAutoRouterSelect(
  request: Request,
  selectorBackends: SelectorBackends,
): Promise<Response> {
  let organizationId: string | undefined;
  try {
    const apiKey = bearerToken(request.headers);
    const resolved = resolveArgs({ routerId: "default", apiKey });
    const credentials = await resolveRouter(resolved);
    organizationId = credentials.organization_id;

    // Agent-session traffic (resolved organizationId) is billed by the session
    // worker; only direct API-key traffic bills org credits.
    const billable = resolved.organizationId === undefined;
    assertOrgCreditsForSelectionFee(billable, credentials);

    const payload = await parseJsonRequest<ChatCompletionRequest>(request);
    const { candidates, previousDecision, selectorInput } = decodeUntrustedSelectorRequest(payload);

    // No server-side context-window sizing: imported_evals arrive
    // pre-formatted, so the input cannot be rebuilt through buildSizedSelectorRequest.
    const grpoPolicy = selectorBackends.grpoPolicy;
    const safeMessages = selectorSafeMessages(selectorInput.messages);
    const preparedMessages = grpoPolicy.prepareMessages?.(safeMessages) ?? safeMessages;
    const preparedSelectorInput: SelectorInput = { ...selectorInput, messages: preparedMessages };
    assertAnonymizableSelectorInput(preparedSelectorInput, candidates);

    const startedAt = Date.now();

    const run: SelectorRun = await grpoPolicy.select({
      messages: preparedMessages,
      candidates,
      ...(previousDecision !== undefined ? { previousDecision } : {}),
      selectorModel: grpoPolicy.selectorModel,
      selectorInput: preparedSelectorInput,
      selectorRequest: payload,
      startedAt,
    });

    if (billable) {
      trackBackgroundTelemetry(billAutoRouterCall(organizationId, startedAt));
    }

    return new Response(decisionToResponseText(run.decision, run.outputText), {
      headers: { "content-type": "text/plain; charset=utf-8" },
    });
  } catch (error) {
    const response = errorResponse(error);
    captureRequestError(error, {
      request,
      routerId: "auto-router",
      sourceProtocol: "openai_chat",
      status: response.status,
      ...(organizationId !== undefined ? { organizationId } : {}),
    });
    return response;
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

async function billAutoRouterCall(organizationId: string, startedAt: number): Promise<void> {
  await reportRoutingUsage(
    {
      organizationId,
      routerId: "auto-router",
      provider: AUTO_ROUTER_PROVIDER,
      model: AUTO_ROUTER_MODEL,
      startedAt: new Date(startedAt),
    },
    {
      responseId: `auto-router-${randomUUID()}`,
      usage: {
        input: 0,
        output: 0,
        cost: { total: AUTO_ROUTER_COST_PER_CALL_USD },
      },
    },
  );
}
