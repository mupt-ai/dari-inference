import {
  assertAnonymizableSelectorInput,
  decodeUntrustedSelectorRequest,
  isRecord,
  selectorSafeMessages,
  type ChatCompletionRequest,
  type RoutingDecision,
  type SelectorInput,
} from "@mupt-ai/dari-router/policy-engine";
import { selectModel } from "@mupt-ai/dari-gateway/strategies/routing";
import { relevantEvals } from "@mupt-ai/dari-gateway/strategies/eval_relevance";
import { publicCatalogSelectorEvals } from "@mupt-ai/dari-gateway/context/eval_catalog";
import type { ResolvedRouter } from "@mupt-ai/dari-gateway/types";
import { defaultRouter, liveRouter, modelSettings } from "../store/resolve_reads";
import { publicEvalCatalog, resolvedEvals } from "../resolve/resolve";
import { routerModelExecutionConfigs } from "../resolve/catalog";
import { sharedRoutingDb } from "../db/client";
import { randomUUID } from "node:crypto";

import { bearerToken } from "@mupt-ai/dari-gateway/http/auth";
import { errorResponse, HttpError } from "@mupt-ai/dari-gateway/http/errors";
import { captureRequestError } from "../observability/sentry";
import { authenticateApiKey } from "../auth/api_keys";
import type { RoutingDb } from "../db/client";
import { autoroutingAllowed, creditExhausted } from "../store/billing";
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
  authorizeAutoRouter: AutoRouterAuthorizer,
  gatewayRouterId?: string,
  db: () => RoutingDb = sharedRoutingDb,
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

    let run: SelectorRun;
    if (gatewayRouterId !== undefined) {
      const evidence = await gatewayEvidence(db(), organizationId, gatewayRouterId);
      const refs = publicCatalogSelectorEvals(evidence.public_eval_catalog);
      const evals = selectorBackend.evalRelevance
        ? (await relevantEvals({ credentials: evidence, selectorMessages: safeMessages, config: selectorBackend.evalRelevance })).evals
        : evidence.evals;
      run = await selectModel({ selectorBackend, candidates, messages: safeMessages, previousDecision,
        costEstimates: selectorInput.cost_estimates ?? undefined, leaseHistory: selectorInput.lease_history,
        leaseContextEnabled: selectorInput.lease_history !== undefined, evals,
        imputeEvalScores: evidence.impute, imputationReferenceEvals: refs });
    } else run = await selectorBackend.select({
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

async function gatewayEvidence(db: RoutingDb, organizationId: string, id: string) {
  const { configs, evals, impute } = await db.run(async (sql) => {
    const router = id === "default" ? await defaultRouter(sql, organizationId) : await liveRouter(sql, id);
    if (!router || router.organization_id !== organizationId) throw new HttpError(404, "Router not found.", "not_found_error");
    const settings = await modelSettings(sql, router.id);
    const models = settings.map(row => row.model_id);
    const configs = await routerModelExecutionConfigs(sql, models, { organizationId,
      modelProviders: Object.fromEntries(settings.map(row => [row.model_id, row.provider])) });
    return { configs, impute: router.eval_score_imputation,
      evals: await resolvedEvals(sql, organizationId, models, configs, router.eval_score_imputation) };
  });
  return { impute, evals: evals as NonNullable<ResolvedRouter["evals"]>,
    public_eval_catalog: await publicEvalCatalog(db, configs) as ResolvedRouter["public_eval_catalog"] };
}

export interface AutoRouterAuthorization {
  organization_id: string;
  autorouting_enabled: boolean;
  credit_exhausted: boolean;
}

export type AutoRouterAuthorizer = (apiKey: string) => Promise<AutoRouterAuthorization>;

/**
 * Authenticate the key and read the org's entitlements straight from
 * Postgres. Selection runs no model on the caller's credentials, so this
 * never resolves a router: a default router whose subscription is
 * unavailable must not block selection. Any key type is accepted.
 */
export function authorizeAutoRouterFromDb(db: () => RoutingDb): AutoRouterAuthorizer {
  return async (apiKey) => {
    try {
      return await db().run(async (sql) => {
        const auth = await authenticateApiKey(sql, apiKey, { requiredKeyType: null });
        if (auth === null) {
          throw new HttpError(401, "Missing or invalid API key.", "routing_key_resolution_failed");
        }
        return {
          organization_id: auth.organizationId,
          autorouting_enabled: await autoroutingAllowed(sql, auth.organizationId),
          credit_exhausted: await creditExhausted(sql, auth.organizationId),
        };
      });
    } catch (error) {
      if (error instanceof HttpError) throw error;
      throw new HttpError(502, "Auto Router authorization failed.", "routing_key_resolution_failed");
    }
  };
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
