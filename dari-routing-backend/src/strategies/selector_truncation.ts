// Selector prompt sizing. The selector can see a front-trimmed view of the
// conversation; the eventual provider call still receives the full request.

import { CHARS_PER_TOKEN } from "../context/cost";
import { HttpError } from "../http/errors";
import { modelContextWindow } from "../providers/pi";
import { isRecord, type ChatMessage } from "../types";

const SELECTOR_TRUNCATION_MARKER = "<earlier messages truncated for routing>";
const MARKER_MESSAGE: ChatMessage = { role: "user", content: SELECTOR_TRUNCATION_MARKER };

export async function selectorContextWindowChars(selectorModel: string): Promise<number> {
  const contextWindow = await modelContextWindow(selectorModel);
  if (contextWindow === null) {
    throw new HttpError(
      500,
      `No context window is configured for selector model ${selectorModel}.`,
      "configuration_error"
    );
  }
  return contextWindow * CHARS_PER_TOKEN;
}

// Drop oldest messages first — in multi-turn conversations the latest
// messages carry the routing signal.
export function trimMessagesFromFront(messages: ChatMessage[], dropChars: number): ChatMessage[] {
  const targetLength = Math.max(0, JSON.stringify(messages).length - Math.max(0, dropChars));
  const kept = [...messages];
  while (kept.length > 1 && JSON.stringify([MARKER_MESSAGE, ...kept]).length > targetLength) {
    kept.shift();
  }

  const marked = [MARKER_MESSAGE, ...kept];
  if (JSON.stringify(marked).length <= targetLength) return marked;

  if (kept.length === 1) {
    const trimmableContent = trimSourceContent(kept[0]);
    if (trimmableContent === null) return [MARKER_MESSAGE];
    const prefix = `${SELECTOR_TRUNCATION_MARKER}\n`;
    let content = `${prefix}${trimmableContent}`;
    while (content.length > prefix.length) {
      const excess = JSON.stringify([{ ...kept[0], content }]).length - targetLength;
      if (excess <= 0) break;
      content = `${prefix}${content.slice(prefix.length + excess)}`;
    }
    return [{ ...kept[0], content }];
  }

  return [MARKER_MESSAGE];
}

function trimSourceContent(message: ChatMessage): string | null {
  if (typeof message.content === "string") return message.content;
  if (!Array.isArray(message.content)) return null;
  return message.content.map(formatContentPartForTrim).join("\n");
}

function formatContentPartForTrim(part: Record<string, unknown>): string {
  if (isRecord(part) && part.type === "text" && typeof part.text === "string") return part.text;
  if (isRecord(part) && part.type === "image_url") return "<image omitted>";
  return JSON.stringify(part);
}
