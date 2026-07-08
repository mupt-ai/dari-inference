import { errorResponse } from "../errors";
import { bearerToken } from "../auth";
import { chatCompletionResponse, sseStream } from "../openai";
import { handleRoutedCompletion } from "../routed_completion";
import type { ChatCompletionRequest } from "../types";
import { parseJsonRequest } from "./json";

export async function handleChatCompletions(request: Request, routerId: string): Promise<Response> {
  try {
    bearerToken(request.headers);
    const payload = await parseJsonRequest<ChatCompletionRequest>(request);
    return await handleRoutedCompletion({
      request,
      routerId,
      payload: { ...payload, source_protocol: "openai_chat" },
      responseBody: chatCompletionResponse,
      streamBody: sseStream,
      streamContentType: "text/event-stream",
    });
  } catch (error) {
    return errorResponse(error);
  }
}
