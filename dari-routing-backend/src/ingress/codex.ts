import { bearerToken } from "../http/auth";
import { errorResponse } from "../http/errors";
import { captureRequestError } from "../observability/sentry";
import { openAIResponsesResponse } from "../protocol/output/openai_responses";
import { openAIResponsesSseStream } from "../protocol/output/openai_responses_stream";
import { openAIResponsesToInteraction } from "../protocol/input/openai_responses";
import { parseJsonRequest } from "./json";
import { handleRoutedCompletion } from "../runtime/routed_completion";
import type { SelectorBackends } from "../strategies/routing";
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
      errorResponse,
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

