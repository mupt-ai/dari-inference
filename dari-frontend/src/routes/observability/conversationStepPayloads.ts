import { errorMessage } from "../../lib/utils";
import type { RoutingActivitySourceProtocol } from "../../lib/routingActivitySources";
import type { RoutingClientRequestFormat } from "../../lib/routingConversations";
import {
  conversationOutput,
  latestConversationInputs,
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
  request: PayloadResult<ConversationInput[]>;
  response: PayloadResult<ConversationOutput>;
};

export async function loadConversationStepPayloads({
  requestUrl,
  responseUrl,
  responseFormat,
  requestFormat,
  signal,
  loadPayload,
}: {
  requestUrl: string | null;
  responseUrl: string | null;
  responseFormat: RoutingActivitySourceProtocol;
  requestFormat: RoutingClientRequestFormat | null;
  signal: AbortSignal;
  loadPayload: ConversationPayloadLoader;
}): Promise<ConversationStepPayloads> {
  const [request, response] = await Promise.all([
    loadPayloadResult(requestUrl, signal, loadPayload, (payload) =>
      requestFormat ? latestConversationInputs(payload, requestFormat) : null,
    ),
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
