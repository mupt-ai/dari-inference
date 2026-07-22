import {
  handleModels,
  handleResponses,
  handleResponsesWebSocketFallback,
} from "../ingress/codex";
import { handleChatCompletions } from "../ingress/chat_completions";
import { handleAnthropicMessages } from "../ingress/anthropic_messages";
import { errorResponse, HttpError } from "./errors";

const port = Number(process.env.PORT ?? "8080");

export async function handleRequest(request: Request): Promise<Response> {
  const url = new URL(request.url);
  if (
    request.method === "GET" &&
    (url.pathname === "/healthz" || url.pathname === "/health")
  ) {
    return Response.json({ status: "ok" });
  }

  const chatMatch = url.pathname.match(/^\/([^/]+)(?:\/v1)?\/chat\/completions$/);
  if (request.method === "POST" && chatMatch) {
    return await handleChatCompletions(request, chatMatch[1]);
  }

  const responsesMatch = url.pathname.match(/^\/([^/]+)(?:\/v1)?\/responses$/);
  if (responsesMatch) {
    if (request.method === "GET") return handleResponsesWebSocketFallback();
    if (request.method === "POST") return await handleResponses(request, responsesMatch[1]);
  }

  const anthropicMessagesMatch = url.pathname.match(/^\/([^/]+)(?:\/v1)?\/messages$/);
  if (request.method === "POST" && anthropicMessagesMatch) {
    return await handleAnthropicMessages(request, anthropicMessagesMatch[1]);
  }

  const modelsMatch = url.pathname.match(/^\/([^/]+)(?:\/v1)?\/models$/);
  if (request.method === "GET" && modelsMatch) {
    return await handleModels(request, modelsMatch[1]);
  }

  return errorResponse(new HttpError(404, "Not found", "not_found"));
}

export function startServer(listenPort: number = port) {
  // The selector runs before the first response byte, and routed models can
  // remain silent while reasoning. Disable Bun's default 10s idle timeout;
  // clients and infrastructure still bound total request lifetime.
  return Bun.serve({ port: listenPort, fetch: handleRequest, idleTimeout: 0 });
}

if (import.meta.main) {
  startServer();
  console.log(`dari-routing-backend listening on ${port}`);
}
