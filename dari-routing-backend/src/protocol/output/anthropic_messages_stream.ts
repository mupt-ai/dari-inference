import { piMessageToInteractionOutput } from "../../providers/pi_output";
import { providerToolCallIdentity } from "../../interaction/tool_identity";
import type { InteractionOutput, InteractionRequest, ProviderIdentity } from "../../interaction/types";
import {
  isProviderFailureMessage,
  providerFailure,
  providerFailureFromCaught,
  providerFailureFromEvent,
  providerFailureMessage,
  type ProviderStreamOutcome,
} from "../../runtime/provider_stream_outcome";
import {
  anthropicMessageId,
  anthropicReasoningBlock,
  anthropicRouting,
  anthropicStopReason,
} from "./anthropic_messages_output";

export function anthropicMessagesSseStream(args: {
  id: string;
  model: string;
  routing: RoutingDecision;
  events: AsyncIterable<Record<string, unknown>>;
  source: ProviderIdentity;
  request: InteractionRequest;
  conversationId?: string;
  onFinal?: (outcome: ProviderStreamOutcome) => void;
  beforeClose?: (outcome: ProviderStreamOutcome) => Promise<void> | void;
}): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  const id = anthropicMessageId(args.id);
  let cancelled = false;
  let finalized = false;
  let terminalOutcome: ProviderStreamOutcome | null = null;

  const finalize = (outcome: ProviderStreamOutcome) => {
    if (finalized) return;
    finalized = true;
    args.onFinal?.(outcome);
  };

  return new ReadableStream({
    cancel() {
      cancelled = true;
      finalize(terminalOutcome ?? { status: "aborted", message: null });
    },
    async start(controller) {
      const send = (event: string, payload: Record<string, unknown>) => {
        if (cancelled) return;
        controller.enqueue(encoder.encode(`event: ${event}\ndata: ${JSON.stringify(payload)}\n\n`));
      };

      send("message_start", {
        type: "message_start",
        message: {
          id,
          type: "message",
          role: "assistant",
          model: args.model,
          content: [],
          stop_reason: null,
          stop_sequence: null,
          usage: { input_tokens: 0, output_tokens: 0 },
          dari_routing: anthropicRouting(args.routing, args.conversationId),
        },
      });

      const argumentDeltaIndexes = new Set<number>();
      const redactedThinkingIndexes = new Set<number>();
      const thinkingTextByIndex = new Map<number, string>();

      try {
        for await (const event of args.events) {
          if (cancelled) break;
          const type = event.type;
          const index = contentIndex(event);
          if (type === "text_start" && index !== null) {
            send("content_block_start", {
              type: "content_block_start",
              index,
              content_block: { type: "text", text: "" },
            });
          } else if (type === "text_delta" && index !== null && typeof event.delta === "string") {
            send("content_block_delta", {
              type: "content_block_delta",
              index,
              delta: { type: "text_delta", text: event.delta },
            });
          } else if (type === "text_end" && index !== null) {
            send("content_block_stop", { type: "content_block_stop", index });
          } else if (type === "thinking_start" && index !== null) {
            thinkingTextByIndex.set(index, "");
            const reasoning = reasoningFromPartial(event.partial, index, args.source, args.request);
            if (reasoning?.continuation?.kind === "anthropic_redacted_thinking") {
              redactedThinkingIndexes.add(index);
              send("content_block_start", {
                type: "content_block_start",
                index,
                content_block: anthropicReasoningBlock(reasoning),
              });
            } else {
              send("content_block_start", {
                type: "content_block_start",
                index,
                content_block: { type: "thinking", thinking: "", signature: "" },
              });
            }
          } else if (type === "thinking_delta" && index !== null && typeof event.delta === "string") {
            if (!redactedThinkingIndexes.has(index)) {
              thinkingTextByIndex.set(index, `${thinkingTextByIndex.get(index) ?? ""}${event.delta}`);
              send("content_block_delta", {
                type: "content_block_delta",
                index,
                delta: { type: "thinking_delta", thinking: event.delta },
              });
            }
          } else if (type === "thinking_end" && index !== null) {
            if (!redactedThinkingIndexes.has(index)) {
              const reasoning = reasoningFromPartial(event.partial, index, args.source, args.request);
              const thinkingText = thinkingTextByIndex.get(index) ?? "";
              const fallbackReasoning: Extract<InteractionOutput["items"][number], { type: "reasoning" }> = {
                type: "reasoning",
                summary: thinkingText ? [thinkingText] : [],
                content: [],
                source: args.source,
              };
              const block = anthropicReasoningBlock(reasoning ?? fallbackReasoning);
              const signature = String(block.signature);
              send("content_block_delta", {
                type: "content_block_delta",
                index,
                delta: { type: "signature_delta", signature },
              });
            }
            thinkingTextByIndex.delete(index);
            send("content_block_stop", { type: "content_block_stop", index });
          } else if (type === "toolcall_start" && index !== null) {
            const toolCall = toolCallFromEvent(event);
            const providerId = stringValue(event.toolCallId) ?? stringValue(toolCall.id) ?? `toolu_${index}`;
            const identity = providerToolCallIdentity(providerId, args.source);
            send("content_block_start", {
              type: "content_block_start",
              index,
              content_block: {
                type: "tool_use",
                id: identity.callId,
                name: stringValue(event.toolName) ?? stringValue(toolCall.name) ?? "tool",
                input: {},
              },
            });
          } else if (type === "toolcall_delta" && index !== null && typeof event.delta === "string") {
            argumentDeltaIndexes.add(index);
            send("content_block_delta", {
              type: "content_block_delta",
              index,
              delta: { type: "input_json_delta", partial_json: event.delta },
            });
          } else if (type === "toolcall_end" && index !== null) {
            if (!argumentDeltaIndexes.has(index)) {
              const toolCall = toolCallFromEvent(event);
              send("content_block_delta", {
                type: "content_block_delta",
                index,
                delta: {
                  type: "input_json_delta",
                  partial_json: JSON.stringify(isRecord(toolCall.arguments) ? toolCall.arguments : {}),
                },
              });
            }
            send("content_block_stop", { type: "content_block_stop", index });
          } else if (type === "server_tool_call_start" && index !== null) {
            const serverToolCall = isRecord(event.serverToolCall) ? event.serverToolCall : {};
            const id = stringValue(serverToolCall.id) ?? `st_${index}`;
            send("content_block_start", {
              type: "content_block_start",
              index,
              content_block: {
                type: "server_tool_use",
                id,
                name: stringValue(serverToolCall.name) ?? "tool_search_tool",
                input: {},
              },
            });
            send("content_block_delta", {
              type: "content_block_delta",
              index,
              delta: {
                type: "input_json_delta",
                partial_json: JSON.stringify(isRecord(serverToolCall.arguments) ? serverToolCall.arguments : {}),
              },
            });
          } else if (type === "server_tool_call_end" && index !== null) {
            send("content_block_stop", { type: "content_block_stop", index });
          } else if (type === "tool_search_result_start" && index !== null) {
            const result = isRecord(event.toolSearchResult) ? event.toolSearchResult : {};
            const content = Array.isArray(result.content) ? result.content.map((ref) => {
              if (isRecord(ref)) return { type: "tool_reference", tool_name: String(ref.tool_name ?? "") };
              return ref;
            }) : [];
            send("content_block_start", {
              type: "content_block_start",
              index,
              content_block: {
                type: "tool_search_tool_result",
                tool_use_id: String(result.toolUseId ?? ""),
                content,
              },
            });
          } else if (type === "tool_search_result_end" && index !== null) {
            send("content_block_stop", { type: "content_block_stop", index });
          } else if (type === "done") {
            if (!isRecord(event.message)) throw new Error("Provider stream ended without a terminal message.");
            if (isProviderFailureMessage(event.message)) {
              terminalOutcome = { status: "provider_error", message: event.message };
              sendProviderError(send, event.message);
            } else {
              const output = piMessageToInteractionOutput(event.message, args.source, args.request);
              terminalOutcome = { status: "completed", message: event.message, output };
              send("message_delta", {
                type: "message_delta",
                delta: { stop_reason: anthropicStopReason(output), stop_sequence: null },
                usage: { output_tokens: output.usage.output },
              });
            }
            break;
          } else if (type === "error") {
            const message = providerFailureFromEvent(event);
            terminalOutcome = { status: "provider_error", message };
            sendProviderError(send, message);
            break;
          }
        }
        if (!terminalOutcome && !cancelled) {
          const message = providerFailure("Provider stream ended without a terminal event.");
          terminalOutcome = { status: "provider_error", message };
          sendProviderError(send, message);
        }
      } catch (error) {
        if (!cancelled) {
          const message = providerFailureFromCaught(error);
          terminalOutcome = { status: "provider_error", message };
          sendProviderError(send, message);
        }
      } finally {
        const outcome = terminalOutcome ?? { status: "aborted", message: null };
        if (!finalized) {
          try {
            await args.beforeClose?.(outcome);
          } catch (error) {
            console.error("stream finalization barrier failed", error);
          }
        }
        if (finalized) return;
        if (outcome.status === "completed") send("message_stop", { type: "message_stop" });
        controller.close();
        finalize(outcome);
      }
    },
  });
}

function reasoningFromPartial(
  partial: unknown,
  index: number,
  source: ProviderIdentity,
  request: InteractionRequest
): Extract<InteractionOutput["items"][number], { type: "reasoning" }> | null {
  if (!isRecord(partial)) return null;
  const output = piMessageToInteractionOutput(partial, source, request);
  const item = output.items[index];
  return item?.type === "reasoning" ? item : null;
}

function contentIndex(event: Record<string, unknown>): number | null {
  if (typeof event.contentIndex === "number") return event.contentIndex;
  return typeof event.index === "number" ? event.index : null;
}

function toolCallFromEvent(event: Record<string, unknown>): Record<string, unknown> {
  if (isRecord(event.toolCall)) return event.toolCall;
  if (!isRecord(event.partial) || !Array.isArray(event.partial.content)) return {};
  const index = contentIndex(event);
  const block = index === null ? undefined : event.partial.content[index];
  return isRecord(block) && block.type === "toolCall" ? block : {};
}

function stringValue(value: unknown): string | undefined {
  return typeof value === "string" && value ? value : undefined;
}

function sendProviderError(
  send: (event: string, payload: Record<string, unknown>) => void,
  message: Record<string, unknown>
): void {
  send("error", {
    type: "error",
    error: { type: "api_error", message: providerFailureMessage(message) },
  });
}
import { isRecord, type RoutingDecision } from "@mupt-ai/dari-router/policy-engine";
