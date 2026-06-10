// Bounce-driven repair of oversized selector prompts. The selector request is
// sent untruncated first; only a provider context-length error triggers a
// trim, so no token-counting heuristic runs on the happy path. Lossy routing
// is acceptable — the provider call always gets the full content.

import { CHARS_PER_TOKEN } from "./cost";
import { providerForModel } from "./model";
import { modelContextWindow } from "./pi";
import type { ChatMessage } from "./types";

// Output-token reserve in the selector prompt budget (also the selector
// request's max_tokens).
export const SELECTOR_MAX_OUTPUT_TOKENS = 300;
const SELECTOR_TRUNCATION_MARKER = "<earlier messages truncated for routing>";

// Returns a front-trimmed copy of messages sized to fit the selector model's
// context window, or null when the error is not a context-length error (the
// caller should give up rather than retry).
export async function truncateForContextError(
  messages: ChatMessage[],
  errorText: string,
  selectorModel: string
): Promise<ChatMessage[] | null> {
  if (!isContextLengthError(errorText)) return null;
  const dropChars = await contextOvershootChars(errorText, selectorModel, messages);
  return trimMessagesFromFront(messages, dropChars);
}

function isContextLengthError(text: string): boolean {
  return /context_length_exceeded|maximum context length|context window|prompt is too long|too many tokens/i.test(text);
}

// Limit extraction is coupled to the selector model's provider family.
// dari/routing runs an openai/* selector, so the OpenAI error shape ships
// first; adding a different selector provider later means adding its parser.
function parseContextLimit(provider: string, text: string): { max: number; requested: number } | null {
  if (provider === "openai") {
    const match = text.match(/maximum context length is (\d+) tokens.*?(\d+) tokens/is);
    if (match) {
      const max = Number(match[1]);
      const requested = Number(match[2]);
      if (Number.isFinite(max) && Number.isFinite(requested) && requested > max) {
        return { max, requested };
      }
    }
  }
  return null;
}

async function contextOvershootChars(
  errorText: string,
  selectorModel: string,
  messages: ChatMessage[]
): Promise<number> {
  const parsed = parseContextLimit(providerForModel(selectorModel), errorText);
  if (parsed) {
    return Math.ceil((parsed.requested - parsed.max) * 1.05) * CHARS_PER_TOKEN;
  }
  // Unparsable context error: trim to the registry context window estimate.
  const contextWindow = (await modelContextWindow(selectorModel)) ?? 128000;
  const budgetChars = Math.floor(contextWindow * 0.95 - SELECTOR_MAX_OUTPUT_TOKENS) * CHARS_PER_TOKEN;
  const currentChars = JSON.stringify(messages).length;
  return Math.max(currentChars - budgetChars, Math.ceil(currentChars * 0.2));
}

// Drop oldest messages first — in multi-turn conversations the latest
// messages carry the routing signal.
function trimMessagesFromFront(messages: ChatMessage[], dropChars: number): ChatMessage[] {
  let remaining = Math.max(0, dropChars);
  const kept = [...messages];
  while (kept.length > 1 && remaining > 0) {
    remaining -= JSON.stringify(kept[0]).length;
    kept.shift();
  }
  if (remaining > 0 && kept.length === 1 && typeof kept[0].content === "string") {
    kept[0] = { ...kept[0], content: kept[0].content.slice(remaining) };
  }
  return [{ role: "user", content: SELECTOR_TRUNCATION_MARKER }, ...kept];
}
