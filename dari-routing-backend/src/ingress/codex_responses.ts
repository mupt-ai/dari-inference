import { bearerToken, resolveArgs } from "../http/auth";
import { errorResponse } from "../http/errors";
import { openAIResponsesToInteraction } from "../interaction/openai_responses";
import { responsesSseStream } from "../interaction/openai_responses_stream";
import { parseJsonRequest } from "./json";
import { handleRoutedCompletion } from "../runtime/routed_completion";
import { resolveRouter } from "../strategies/routing";
import {
  codexModelsResponse,
  responsesResponse,
} from "../responses";

export async function handleResponses(request: Request, routerId: string): Promise<Response> {
  try {
    const apiKey = bearerToken(request.headers);
    const rawPayload = await parseJsonRequest<Record<string, unknown>>(request);
    const payload = openAIResponsesToInteraction(rawPayload);
    return await handleRoutedCompletion({
      request,
      routerId,
      apiKey,
      payload,
      responseBody: responsesResponse,
      streamBody: responsesSseStream,
    });
  } catch (error) {
    return errorResponse(error);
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
    return Response.json(codexModelsResponse(router), {
      headers: {
        "Cache-Control": "no-store",
      },
    });
  } catch (error) {
    return errorResponse(error);
  }
}
