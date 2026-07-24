import { bearerToken, resolveArgs } from "../http/auth";
import { errorResponse } from "../http/errors";
import { captureRequestError } from "../observability/sentry";
import { openAIResponsesResponse } from "../protocol/output/openai_responses";
import { openAIResponsesSseStream } from "../protocol/output/openai_responses_stream";
import { openAIResponsesToInteraction } from "../protocol/input/openai_responses";
import { parseJsonRequest } from "./json";
import { handleRoutedCompletion } from "../runtime/routed_completion";
import { modelSupportsImageInput } from "../providers/model_capabilities";
import { modelMetadataLookup } from "../providers/pi";
import { resolveRouter } from "../strategies/routing";
import type { SelectorBackends } from "../strategies/routing";
import { codexModelsResponse } from "./codex_models";
import { codexConversationIdentity } from "./harness_conversation_identity";

export async function handleResponses(
  request: Request,
  routerId: string,
  selectorBackends: SelectorBackends,
): Promise<Response> {
  try {
    const apiKey = bearerToken(request.headers);
    const rawPayload = await parseJsonRequest<Record<string, unknown>>(request);
    const payload = openAIResponsesToInteraction(rawPayload);
    return await handleRoutedCompletion({
      request,
      routerId,
      apiKey,
      payload,
      responseBody: openAIResponsesResponse,
      streamBody: openAIResponsesSseStream,
      selectorBackends,
      harnessConversationIdentity: codexConversationIdentity(
        request.headers,
        rawPayload,
      ),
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

export async function handleModels(request: Request, routerId: string): Promise<Response> {
  try {
    const apiKey = bearerToken(request.headers);
    const router = await resolveRouter(resolveArgs({ routerId, apiKey }));
    const metadataLookup = await modelMetadataLookup(router.model_configs);
    const imageInput = router.enabled_models.some((model) => modelSupportsImageInput(metadataLookup(model)));
    return Response.json(codexModelsResponse(router, imageInput), {
      headers: {
        "Cache-Control": "no-store",
      },
    });
  } catch (error) {
    const response = errorResponse(error);
    captureRequestError(error, {
      request,
      routerId,
      sourceProtocol: "openai_models",
      status: response.status,
    });
    return response;
  }
}
