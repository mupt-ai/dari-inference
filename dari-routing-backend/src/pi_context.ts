import type { ChatCompletionRequest, ChatMessage } from "./types";

export function buildContext(request: ChatCompletionRequest): Record<string, unknown> {
  const systemParts: string[] = [];
  const messages: Array<Record<string, unknown>> = [];
  const toolNamesById = new Map<string, string>();
  const timestamp = Date.now();

  for (const message of request.messages ?? []) {
    if (message.role === "system" || message.role === "developer") {
      const text = messageText(message);
      if (text) systemParts.push(text);
      continue;
    }
    if (message.role === "user") {
      messages.push({ role: "user", content: userContent(message.content), timestamp });
    } else if (message.role === "assistant") {
      const content = assistantContent(message);
      rememberToolCallNames(toolNamesById, content);
      messages.push({
        role: "assistant",
        content,
        api: "openai-compatible-history",
        provider: "openai-compatible-history",
        model: "unknown",
        usage: zeroUsage(),
        stopReason: "stop",
        timestamp,
      });
    } else if (message.role === "tool") {
      const toolCallId = message.tool_call_id ?? "";
      messages.push({
        role: "toolResult",
        toolCallId,
        toolName: toolNamesById.get(toolCallId) ?? "tool",
        content: toolResultContent(message.content),
        isError: false,
        timestamp,
      });
    }
  }

  const context: Record<string, unknown> = { messages };
  if (systemParts.length > 0) context.systemPrompt = systemParts.join("\n\n");
  if (request.tools?.length) context.tools = request.tools.map(openAiToolToPiTool);
  return context;
}

function userContent(value: ChatMessage["content"]): unknown {
  if (value === undefined || value === null) return "";
  if (typeof value === "string") return value;
  return value.map(contentPartToPi);
}

function rememberToolCallNames(toolNamesById: Map<string, string>, content: Array<Record<string, unknown>>): void {
  for (const item of content) {
    if (item.type !== "toolCall" || typeof item.id !== "string" || !item.id) continue;
    if (typeof item.name === "string" && item.name) toolNamesById.set(item.id, item.name);
  }
}

function assistantContent(message: ChatMessage): Array<Record<string, unknown>> {
  const content: Array<Record<string, unknown>> = [];
  const text = messageText(message);
  if (text) content.push({ type: "text", text });
  for (const call of message.tool_calls ?? []) {
    const fn = call.function;
    if (!isRecord(fn)) continue;
    content.push({
      type: "toolCall",
      id: typeof call.id === "string" ? call.id : "",
      name: typeof fn.name === "string" ? fn.name : "tool",
      arguments: parseToolArguments(fn.arguments),
    });
  }
  return content.length ? content : [{ type: "text", text: "" }];
}

function toolResultContent(value: ChatMessage["content"]): Array<Record<string, unknown>> {
  if (value === undefined || value === null) return [];
  if (typeof value === "string") return [{ type: "text", text: value }];
  return value.map(contentPartToPi);
}

function contentPartToPi(part: Record<string, unknown>): Record<string, unknown> {
  if (part.type === "text" && typeof part.text === "string") return { type: "text", text: part.text };
  if (part.type === "image_url" && isRecord(part.image_url) && typeof part.image_url.url === "string") {
    const commaIndex = part.image_url.url.indexOf(",");
    const header = commaIndex === -1 ? "" : part.image_url.url.slice(0, commaIndex);
    const data = commaIndex === -1 ? "" : part.image_url.url.slice(commaIndex + 1);
    const mime = header.startsWith("data:") ? header.slice(5).replace(/;base64$/i, "") : "image/png";
    return { type: "image", mimeType: mime, data };
  }
  return { type: "text", text: "" };
}

function openAiToolToPiTool(tool: Record<string, unknown>): Record<string, unknown> {
  const fn = tool.function;
  if (!isRecord(fn)) return tool;
  return {
    name: typeof fn.name === "string" ? fn.name : "tool",
    description: typeof fn.description === "string" ? fn.description : "",
    parameters: isRecord(fn.parameters) ? fn.parameters : { type: "object", properties: {} },
  };
}

function messageText(message: ChatMessage): string {
  if (typeof message.content === "string") return message.content;
  if (!Array.isArray(message.content)) return "";
  return message.content
    .filter((part) => part.type === "text" && typeof part.text === "string")
    .map((part) => String(part.text))
    .join("\n");
}

function parseToolArguments(value: unknown): Record<string, unknown> {
  if (isRecord(value)) return value;
  if (typeof value !== "string" || value.trim() === "") return {};
  try {
    const parsed = JSON.parse(value);
    return isRecord(parsed) ? parsed : {};
  } catch {
    return {};
  }
}

function zeroUsage(): Record<string, unknown> {
  return { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
