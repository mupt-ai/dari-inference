import type { Message, Step, ToolDef } from "@mupt-ai/forge";

export function normalizeStep(raw: unknown, fallbackSessionId: string): Step {
  const value = asRecord(raw);
  const type = String(value.type ?? value.kind ?? "done");
  const sessionId = String(value.sessionId ?? fallbackSessionId);
  if (type === "model_request") {
    const request = asRecord(value.request);
    return {
      type: "model_request",
      sessionId,
      requestId: String(value.requestId ?? crypto.randomUUID()),
      request: {
        model: String(request.model ?? ""),
        system: String(request.system ?? ""),
        messages: (request.messages as Message[]) ?? [],
        tools: (request.tools as ToolDef[]) ?? [],
      },
    };
  }
  if (type === "tool_request") {
    const request = asRecord(value.request);
    return {
      type: "tool_request",
      sessionId,
      requestId: String(value.requestId ?? crypto.randomUUID()),
      request: {
        toolCallId: String(request.toolCallId ?? request.id ?? crypto.randomUUID()),
        name: String(request.name ?? ""),
        args: request.args,
        source: (request.source as "builtin" | "custom" | "extension") ?? "builtin",
        extensionId: request.extensionId ? String(request.extensionId) : undefined,
      },
    };
  }
  if (type === "error") {
    return { type: "error", sessionId, requestId: value.requestId ? String(value.requestId) : undefined, error: { message: String(asRecord(value.error).message ?? value.message ?? "Unknown Pi error"), details: raw } };
  }
  const result = asRecord(value.result);
  return { type: "done", sessionId, result: { text: String(result.text ?? value.text ?? value.content ?? ""), messages: (result.messages as Message[]) ?? [] } };
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" ? value as Record<string, unknown> : {};
}
