import { errorMessage } from "../../lib/utils";
import type { RoutingActivitySourceProtocol } from "../../lib/routingActivitySources";
import {
  conversationOutput,
  latestConversationInput,
  type ConversationInput,
  type ConversationOutput,
} from "./conversationPayloads";

export type ConversationPayloadLoader = (
  url: string,
  signal: AbortSignal,
) => Promise<unknown>;

type PayloadResult<T> = {
  value: T | null;
  error: string | null;
};

export type ConversationStepPayloads = {
  request: PayloadResult<ConversationInput>;
  response: PayloadResult<ConversationOutput>;
};

export async function loadConversationStepPayloads({
  requestUrl,
  responseUrl,
  responseFormat,
  signal,
  loadPayload,
}: {
  requestUrl: string | null;
  responseUrl: string | null;
  responseFormat: RoutingActivitySourceProtocol;
  signal: AbortSignal;
  loadPayload: ConversationPayloadLoader;
}): Promise<ConversationStepPayloads> {
  const [request, response] = await Promise.all([
    loadPayloadResult(requestUrl, signal, loadPayload, latestConversationInput),
    loadPayloadResult(responseUrl, signal, loadPayload, (payload) =>
      conversationOutput(payload, responseFormat),
    ),
  ]);
  return { request, response };
}

async function loadPayloadResult<T>(
  url: string | null,
  signal: AbortSignal,
  loadPayload: ConversationPayloadLoader,
  parse: (payload: unknown) => T | null,
): Promise<PayloadResult<T>> {
  if (!url) return { value: null, error: null };
  try {
    return {
      value: parse(await loadPayload(url, signal)),
      error: null,
    };
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    return { value: null, error: errorMessage(error) };
  }
}
