import { bearerToken } from "../http/auth";
import { errorResponse } from "../http/errors";
import { captureRequestError } from "../observability/sentry";
import { openAIResponsesResponse } from "../protocol/output/openai_responses";
import { openAIResponsesSseStream } from "../protocol/output/openai_responses_stream";
import { openAIResponsesToInteraction } from "../protocol/input/openai_responses";
import { parseJsonRequest } from "./json";
import { handleRoutedCompletion } from "../runtime/routed_completion";
import type { SelectorBackends } from "../strategies/routing";
import {
  codexConversationIdentity,
  codexRequestPurpose,
  codexRequestContext,
} from "../runtime/harness_identity";

export async function handleResponses(
  request: Request,
  routerId: string,
  selectorBackends: SelectorBackends,
): Promise<Response> {
  try {
    const apiKey = bearerToken(request.headers);
    const rawPayload = await parseJsonRequest<Record<string, unknown>>(request);
    const interaction = openAIResponsesToInteraction(rawPayload);
    const requestPurpose = codexRequestPurpose(request.headers, rawPayload);
    const agentContext = codexRequestContext(request.headers, rawPayload);
    const payload = {
      ...interaction,
      ...(requestPurpose === undefined ? {} : { requestPurpose }),
      ...(agentContext === undefined ? {} : { agentContext }),
    };
    const harnessConversationIdentity = codexConversationIdentity(
      request.headers,
      rawPayload,
    );
    // Codex applies its global model_reasoning_effort setting to custom model
    // providers. That preference describes a direct model, not a heterogeneous
    // router, so let Dari select the reasoning effort for verified Codex turns.
    // Parsing above still validates malformed Responses reasoning controls.
    if (harnessConversationIdentity !== undefined) payload.reasoning = undefined;
    return await handleRoutedCompletion({
      request,
      routerId,
      apiKey,
      payload,
      responseBody: openAIResponsesResponse,
      streamBody: openAIResponsesSseStream,
      errorResponse,
      selectorBackends,
      harnessConversationIdentity,
    });
  } catch (error) {
    const response = errorResponse(error);
    captureRequestError(error, {
      request,
      routerId,
      sourceProtocol: "openai_responses",
      status: response.status,
    });
    return response;
  }
}

export function handleResponsesWebSocketFallback(): Response {
  return Response.json(
    {
      error: {
        message: "Responses WebSocket is not supported by this router endpoint; use HTTP Responses.",
        type: "unsupported_transport",
        code: "unsupported_transport",
      },
    },
    {
      status: 426,
      headers: {
        "Cache-Control": "no-store",
      },
    },
  );
}

