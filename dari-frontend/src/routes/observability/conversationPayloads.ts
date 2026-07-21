export type ConversationInput = {
  role: string;
  text: string;
  toolCallId: string | null;
};

export type ConversationToolCall = {
  id: string | null;
  name: string;
  arguments: string | null;
};

export type ConversationOutput = {
  text: string;
  toolCalls: ConversationToolCall[];
};

export function latestConversationInput(payload: unknown): ConversationInput | null {
  const body = objectValue(payload);
  const messages = Array.isArray(body?.messages) ? body.messages : [];
  const message = objectValue(messages.at(-1));
  if (!message) return null;
  return {
    role: stringValue(message.role) ?? "input",
    text: contentText(message.content),
    toolCallId: stringValue(message.tool_call_id),
  };
}

export function conversationOutput(payload: unknown): ConversationOutput | null {
  const body = objectValue(payload);
  const choices = Array.isArray(body?.choices) ? body.choices : [];
  const firstChoice = objectValue(choices[0]);
  const message = objectValue(firstChoice?.message);
  if (!message) return null;
  const toolCalls = Array.isArray(message.tool_calls)
    ? message.tool_calls.flatMap((value) => {
        const toolCall = objectValue(value);
        const fn = objectValue(toolCall?.function);
        const name = stringValue(fn?.name) ?? stringValue(toolCall?.name);
        if (!name) return [];
        return [
          {
            id: stringValue(toolCall?.id),
            name,
            arguments:
              stringValue(fn?.arguments) ?? stringValue(toolCall?.arguments),
          },
        ];
      })
    : [];
  return { text: contentText(message.content), toolCalls };
}

export function conversationPreview(input: ConversationInput | null): {
  title: string;
} | null {
  const normalized = input?.text.replace(/\s+/g, " ").trim();
  if (!normalized) return null;
  return { title: normalized };
}

function contentText(value: unknown): string {
  if (typeof value === "string") return value;
  if (!Array.isArray(value)) return "";
  return value
    .flatMap((part) => {
      if (typeof part === "string") return [part];
      const item = objectValue(part);
      if (!item) return [];
      const text = stringValue(item.text) ?? stringValue(item.content);
      if (text) return [text];
      const type = stringValue(item.type);
      if (type === "image_url" || type === "input_image") return ["[Image]"];
      return [];
    })
    .join("\n");
}

function objectValue(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function stringValue(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}
