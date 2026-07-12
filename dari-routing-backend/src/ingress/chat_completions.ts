import { bearerToken } from "../http/auth";
import { errorResponse } from "../http/errors";
import { chatCompletionsToInteraction } from "../interaction/chat_completions";
import { chatCompletionResponse, sseStream } from "../providers/openai";
import { handleRoutedCompletion } from "../runtime/routed_completion";
import type { ChatCompletionRequest } from "../types";
import { parseJsonRequest } from "./json";

export async function handleChatCompletions(request: Request, routerId: string): Promise<Response> {
  try {
    const apiKey = bearerToken(request.headers);
    const payload = await parseJsonRequest<ChatCompletionRequest>(request);
    return await handleRoutedCompletion({
      request,
      routerId,
      apiKey,
      payload: chatCompletionsToInteraction({ ...payload, source_protocol: "openai_chat" }),
      responseBody: chatCompletionResponse,
      streamBody: sseStream,
    });
  } catch (error) {
    return errorResponse(error);
  }
}
