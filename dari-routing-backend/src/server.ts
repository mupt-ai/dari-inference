import { randomUUID } from "node:crypto";

import { errorResponse, HttpError } from "./errors";
import { providerKeyForSelectedModel, resolveRouter, selectModel, validateRoutingRequest } from "./routing";
import { chatCompletionResponse, sseStream } from "./openai";
import { completeModel, streamModel } from "./pi";
import type { ChatCompletionRequest } from "./types";

const port = Number(process.env.PORT ?? "8080");

export async function handleRequest(request: Request): Promise<Response> {
  const url = new URL(request.url);
  if (request.method === "GET" && (url.pathname === "/healthz" || url.pathname === "/health")) {
    return Response.json({ status: "ok" });
  }
  const match = url.pathname.match(/^\/([^/]+)\/chat\/completions$/);
  if (request.method === "POST" && match) {
    return await handleChatCompletions(request, match[1]);
  }
  return errorResponse(new HttpError(404, "Not found", "not_found"));
}

async function handleChatCompletions(request: Request, routerId: string): Promise<Response> {
  try {
    const apiKey = bearerToken(request.headers);
    const payload = await parseJson(request);
    const credentials = await resolveRouter({ routerId, apiKey });
    const candidateModels = validateRoutingRequest(payload, credentials.enabled_models);
    const decision = await selectModel({ request: payload, candidateModels, evals: credentials.evals ?? [] });
    const selectedApiKey = providerKeyForSelectedModel({ selectedModel: decision.selectedModel, credentials });
    const requestId = request.headers.get("x-request-id") ?? randomUUID();

    if (payload.stream) {
      const events = await streamModel({ model: decision.selectedModel, request: payload, apiKey: selectedApiKey });
      return new Response(sseStream({ id: requestId, model: decision.selectedModel, routing: decision, events }), {
        headers: {
          "Content-Type": "text/event-stream",
          "Cache-Control": "no-cache",
          "Connection": "keep-alive",
        },
      });
    }

    const message = await completeModel({ model: decision.selectedModel, request: payload, apiKey: selectedApiKey });
    if (message.stopReason === "error" || message.stopReason === "aborted") {
      throw new HttpError(502, providerErrorMessage(message), "provider_execution_failed");
    }
    return Response.json(chatCompletionResponse({ id: requestId, model: decision.selectedModel, message, routing: decision }));
  } catch (error) {
    return errorResponse(error);
  }
}

function bearerToken(headers: Headers): string {
  const value = headers.get("authorization") ?? "";
  const [scheme, token] = value.split(/\s+/, 2);
  if (scheme?.toLowerCase() !== "bearer" || !token) {
    throw new HttpError(401, "Missing or invalid routing API key.", "authentication_error");
  }
  return token;
}

function providerErrorMessage(message: Record<string, unknown>): string {
  return typeof message.errorMessage === "string" && message.errorMessage.trim()
    ? message.errorMessage.replace(/sk-[A-Za-z0-9_-]+/g, "sk-…")
    : "Provider request failed.";
}

async function parseJson(request: Request): Promise<ChatCompletionRequest> {
  let payload: unknown;
  try {
    payload = await request.json();
  } catch {
    throw new HttpError(400, "Request body must be valid JSON.", "invalid_request_error");
  }
  if (typeof payload !== "object" || payload === null || Array.isArray(payload)) {
    throw new HttpError(400, "Request body must be a JSON object.", "invalid_request_error");
  }
  return payload as ChatCompletionRequest;
}

if (import.meta.main) {
  Bun.serve({ port, fetch: handleRequest });
  console.log(`dari-routing-backend listening on ${port}`);
}
