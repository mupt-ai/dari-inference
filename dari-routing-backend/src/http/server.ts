import { handleChatCompletions } from "./chat_completions";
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
  const match = url.pathname.match(/^\/([^/]+)\/chat\/completions$/);
  if (request.method === "POST" && match) {
    return await handleChatCompletions(request, match[1]);
  }
  return errorResponse(new HttpError(404, "Not found", "not_found"));
}

export function startServer(listenPort: number = port) {
  // The SLM selector runs before the first response byte is written, and
  // provider streams can stay silent while a routed model reasons. Both can
  // exceed Bun's default 10s idleTimeout, which closes the socket mid-request,
  // so disable it; request lifetimes stay bounded by client and infra timeouts.
  return Bun.serve({ port: listenPort, fetch: handleRequest, idleTimeout: 0 });
}

if (import.meta.main) {
  startServer();
  console.log(`dari-routing-backend listening on ${port}`);
}
