import {
  openAIResponsesOutputItem,
  openAIResponsesOutputItems,
  openAIResponsesResponseId,
  openAIResponsesRouting,
  openAIResponsesTerminal,
  openAIResponsesUsage,
} from "./openai_responses_output";
import { piMessageToInteractionOutput } from "../interaction/pi_output";
import type {
  InteractionOutput,
  InteractionOutputItem,
  InteractionRequest,
  ProviderIdentity,
} from "../interaction/types";
import { isRecord } from "../types";
import type { RoutingDecision } from "../types";
import {
  isProviderFailureMessage,
  providerFailure,
  providerFailureFromCaught,
  providerFailureFromEvent,
  type ProviderStreamOutcome,
} from "../runtime/provider_stream_outcome";

type StreamArgs = {
  id: string;
  model: string;
  routing: RoutingDecision;
  events: AsyncIterable<Record<string, unknown>>;
  source: ProviderIdentity;
  request: InteractionRequest;
  conversationId?: string;
  onFinal?: (outcome: ProviderStreamOutcome) => void;
  // Optional terminal barrier. Streaming deltas are unaffected, but the
  // terminal Responses event and EOF are held until this settles.
  beforeClose?: (outcome: ProviderStreamOutcome) => Promise<void> | void;
};

type Send = (event: string, value: Record<string, unknown>) => void;

export function openAIResponsesSseStream(args: StreamArgs): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  const responseId = openAIResponsesResponseId(args.id);
  const createdAt = Math.floor(Date.now() / 1000);
  const accumulator = new ResponsesAccumulator(args, responseId);
  let finalized = false;
  let cancelled = false;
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
      let sequenceNumber = 0;
      let emitTerminal: (() => void) | null = null;
      const send: Send = (event, value) => {
        if (cancelled) return;
        const data = { type: event, ...value, sequence_number: sequenceNumber++ };
        controller.enqueue(encoder.encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`));
      };
      send("response.created", {
        response: responseEnvelope(args, responseId, createdAt, "in_progress", [], undefined),
      });

      try {
        for await (const event of args.events) {
          if (cancelled) break;
          if (event.type === "done") {
            if (!isRecord(event.message)) throw new Error("Provider stream ended without a terminal message.");
            if (isProviderFailureMessage(event.message)) {
              const message = event.message;
              terminalOutcome = { status: "provider_error", message };
              emitTerminal = () => sendFailure(send, args, responseId, createdAt, accumulator, message);
              break;
            }
            const output = accumulator.complete(event.message, send);
            terminalOutcome = { status: "completed", message: event.message, output };
            const terminal = openAIResponsesTerminal(output);
            emitTerminal = () => {
              send(`response.${terminal.status}`, {
                response: responseEnvelope(
                  args,
                  responseId,
                  createdAt,
                  terminal.status,
                  openAIResponsesOutputItems(output),
                  output
                ),
              });
            };
            break;
          }
          if (event.type === "error") {
            const message = providerFailureFromEvent(event);
            terminalOutcome = { status: "provider_error", message };
            emitTerminal = () => sendFailure(send, args, responseId, createdAt, accumulator, message);
            break;
          }
          accumulator.consume(event, send);
        }
        if (!terminalOutcome && !cancelled) {
          const message = providerFailure("Provider stream ended without a terminal event.");
          terminalOutcome = { status: "provider_error", message };
          emitTerminal = () => sendFailure(send, args, responseId, createdAt, accumulator, message);
        }
      } catch (error) {
        if (!cancelled) {
          const message = providerFailureFromCaught(error);
          terminalOutcome = { status: "provider_error", message };
          emitTerminal = () => sendFailure(send, args, responseId, createdAt, accumulator, message);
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
        emitTerminal?.();
        controller.close();
        finalize(outcome);
      }
    },
  });
}

class ResponsesAccumulator {
  private readonly items = new Map<number, InteractionOutputItem>();
  private readonly addedIndexes = new Set<number>();
  private readonly completedIndexes = new Set<number>();
  private readonly messageIds = new Map<number, string>();
  private readonly reasoningIds = new Map<number, string>();
  private readonly messagePartStarted = new Set<number>();
  private readonly reasoningPartStarted = new Set<number>();
  private readonly reasoningSummaryCompleted = new Set<number>();
  private activeIndex: number | null = null;
  private finalOutput: InteractionOutput | null = null;

  constructor(
    private readonly args: StreamArgs,
    private readonly responseId: string
  ) {}

  consume(event: Record<string, unknown>, send: Send): void {
    const type = event.type;
    if (type === "text_start" || type === "thinking_start" || type === "toolcall_start") {
      const index = this.indexFor(event);
      this.activate(index, send);
      if (type === "thinking_start") this.ensureReasoning(index, send);
      return;
    }
    if (type === "text_delta" && typeof event.delta === "string" && event.delta) {
      const index = this.indexFor(event);
      this.activate(index, send);
      const message = this.ensureMessage(index, send);
      const text = message.content[0]?.type === "text" ? message.content[0].text : "";
      message.content = [{ type: "text", text: text + event.delta }];
      send("response.output_text.delta", {
        item_id: message.id,
        output_index: index,
        content_index: 0,
        delta: event.delta,
      });
      return;
    }
    if (type === "thinking_delta" && typeof event.delta === "string" && event.delta) {
      const index = this.indexFor(event);
      this.activate(index, send);
      const reasoning = this.ensureReasoning(index, send);
      if (!this.reasoningPartStarted.has(index)) {
        this.reasoningPartStarted.add(index);
        send("response.reasoning_summary_part.added", {
          item_id: reasoning.id,
          output_index: index,
          summary_index: 0,
          part: { type: "summary_text", text: "" },
        });
      }
      reasoning.summary[0] = (reasoning.summary[0] ?? "") + event.delta;
      send("response.reasoning_summary_text.delta", {
        item_id: reasoning.id,
        output_index: index,
        summary_index: 0,
        delta: event.delta,
      });
      return;
    }
    if (type === "text_end" || type === "thinking_end" || type === "toolcall_end") {
      const index = this.indexFor(event);
      this.activate(index, send);
      const item = this.itemFromEndEvent(event, index);
      if (item) {
        this.items.set(index, this.withStreamedId(item, index));
        this.sendItemDone(index, send);
      }
      this.activeIndex = null;
    }
  }

  complete(message: Record<string, unknown>, send: Send): InteractionOutput {
    const terminal = piMessageToInteractionOutput(message, this.args.source, this.args.request);
    for (const index of this.items.keys()) {
      if (index >= terminal.items.length) {
        throw new Error(`Provider terminal output omitted streamed output item ${index}.`);
      }
    }
    const items: InteractionOutputItem[] = terminal.items.map((item, index) => {
      const streamed = this.items.get(index);
      if (streamed && !sameOutputIdentity(streamed, item)) {
        throw new Error(`Provider terminal output changed the identity of output item ${index}.`);
      }
      const reconciled = this.withStreamedId(item, index);
      this.items.set(index, reconciled);
      return reconciled;
    });
    terminal.items = items;
    this.finalOutput = terminal;
    for (const index of [...this.items.keys()].sort((a, b) => a - b)) this.sendItemDone(index, send);
    return terminal;
  }

  currentOutputItems(): Array<Record<string, unknown>> {
    if (this.finalOutput) return openAIResponsesOutputItems(this.finalOutput);
    const output = this.baseOutput();
    output.items = [...this.items.entries()]
      .sort(([a], [b]) => a - b)
      .map(([, item]) => item);
    return output.items.length ? openAIResponsesOutputItems(output) : [];
  }

  currentUsage(): Record<string, unknown> {
    return openAIResponsesUsage(this.finalOutput ?? this.baseOutput());
  }

  private ensureMessage(index: number, send: Send): Extract<InteractionOutputItem, { type: "message" }> {
    const existing = this.items.get(index);
    if (existing?.type === "message") return existing;
    const id = this.messageIds.get(index) ?? streamedItemId("msg", this.responseId, index);
    this.messageIds.set(index, id);
    const message: Extract<InteractionOutputItem, { type: "message" }> = {
      type: "message",
      id,
      role: "assistant",
      content: [{ type: "text", text: "" }],
      contentShape: "parts",
      source: this.args.source,
    };
    this.items.set(index, message);
    this.addedIndexes.add(index);
    send("response.output_item.added", {
      output_index: index,
      item: {
        type: "message",
        role: "assistant",
        id,
        status: "in_progress",
        content: [],
      },
    });
    this.sendMessagePartAdded(index, id, send);
    return message;
  }

  private ensureReasoning(index: number, send: Send): Extract<InteractionOutputItem, { type: "reasoning" }> {
    const existing = this.items.get(index);
    if (existing?.type === "reasoning") return existing;
    const id = this.reasoningIds.get(index) ?? streamedItemId("rs", this.responseId, index);
    this.reasoningIds.set(index, id);
    const reasoning: Extract<InteractionOutputItem, { type: "reasoning" }> = {
      type: "reasoning",
      id,
      summary: [],
      content: [],
      source: this.args.source,
    };
    this.items.set(index, reasoning);
    this.addedIndexes.add(index);
    send("response.output_item.added", {
      output_index: index,
      item: { type: "reasoning", id, status: "in_progress", summary: [] },
    });
    return reasoning;
  }

  private itemFromEndEvent(event: Record<string, unknown>, index: number): InteractionOutputItem | null {
    if (isRecord(event.partial)) {
      const output = piMessageToInteractionOutput(event.partial, this.args.source, this.args.request);
      if (output.items[index]) return output.items[index];
    }
    if (event.type === "toolcall_end" && isRecord(event.toolCall)) {
      const output = piMessageToInteractionOutput(
        { content: [{ type: "toolCall", ...event.toolCall }], stopReason: "toolUse" },
        this.args.source,
        this.args.request
      );
      return output.items[0] ?? null;
    }
    return this.items.get(index) ?? null;
  }

  private withStreamedId(item: InteractionOutputItem, index: number): InteractionOutputItem {
    if (item.type === "message" && this.messageIds.has(index)) return { ...item, id: this.messageIds.get(index) };
    if (item.type === "reasoning" && this.reasoningIds.has(index)) return { ...item, id: this.reasoningIds.get(index) };
    return item;
  }

  private sendItemDone(index: number, send: Send): void {
    if (this.completedIndexes.has(index)) return;
    const item = this.items.get(index);
    if (!item) return;
    if (item.type === "reasoning" && !this.finalOutput) return;
    const serialized = openAIResponsesOutputItem(this.finalOutput ?? this.baseOutput(), item, index);
    if (!this.addedIndexes.has(index)) {
      this.addedIndexes.add(index);
      if (item.type === "message") {
        send("response.output_item.added", {
          output_index: index,
          item: {
            type: "message",
            role: "assistant",
            id: serialized.id,
            status: "in_progress",
            content: [],
          },
        });
      } else {
        send("response.output_item.added", { output_index: index, item: serialized });
      }
    }
    if (item.type === "message") {
      const id = String(serialized.id);
      const text = item.content.filter((part) => part.type === "text").map((part) => part.text).join("");
      const part = { type: "output_text", text, annotations: [] };
      this.sendMessagePartAdded(index, id, send);
      send("response.output_text.done", {
        item_id: id,
        output_index: index,
        content_index: 0,
        text,
      });
      send("response.content_part.done", {
        item_id: id,
        output_index: index,
        content_index: 0,
        part,
      });
    }
    if (item.type === "reasoning" && !this.reasoningSummaryCompleted.has(index) && item.summary[0]) {
      this.reasoningSummaryCompleted.add(index);
      send("response.reasoning_summary_text.done", {
        item_id: serialized.id,
        output_index: index,
        summary_index: 0,
        text: item.summary[0],
      });
    }
    this.completedIndexes.add(index);
    send("response.output_item.done", {
      output_index: index,
      item: serialized,
    });
  }

  private sendMessagePartAdded(index: number, id: string, send: Send): void {
    if (this.messagePartStarted.has(index)) return;
    this.messagePartStarted.add(index);
    send("response.content_part.added", {
      item_id: id,
      output_index: index,
      content_index: 0,
      part: { type: "output_text", text: "", annotations: [] },
    });
  }

  private activate(index: number, send: Send): void {
    if (this.activeIndex !== null && this.activeIndex !== index) this.sendItemDone(this.activeIndex, send);
    this.activeIndex = index;
  }

  private indexFor(event: Record<string, unknown>): number {
    const index = event.contentIndex;
    if (typeof index !== "number" || !Number.isInteger(index) || index < 0) {
      throw new Error("Provider stream event is missing a valid contentIndex.");
    }
    return index;
  }

  private baseOutput(): InteractionOutput {
    return {
      responseId: this.responseId,
      createdAtMs: Date.now(),
      source: this.args.source,
      items: [],
      usage: {
        input: 0,
        output: 0,
        cacheRead: 0,
        cacheWrite: 0,
        totalTokens: 0,
        cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
      },
      stopReason: "stop",
    };
  }
}

function sameOutputIdentity(left: InteractionOutputItem, right: InteractionOutputItem): boolean {
  if (left.type !== right.type) return false;
  if (left.type !== "tool_call" || right.type !== "tool_call") return true;
  return left.callId === right.callId
    && left.kind === right.kind
    && left.name === right.name
    && left.namespace === right.namespace;
}

function responseEnvelope(
  args: StreamArgs,
  id: string,
  createdAt: number,
  status: "in_progress" | "completed" | "incomplete" | "failed",
  output: Array<Record<string, unknown>>,
  interaction: InteractionOutput | undefined
): Record<string, unknown> {
  return {
    id,
    object: "response",
    created_at: createdAt,
    status,
    incomplete_details: status === "incomplete" ? { reason: "max_output_tokens" } : null,
    model: args.model,
    output,
    parallel_tool_calls: args.request.parallelToolCalls ?? true,
    ...(interaction ? { usage: openAIResponsesUsage(interaction) } : {}),
    dari_routing: openAIResponsesRouting(args.routing, args.conversationId),
  };
}

function sendFailure(
  send: Send,
  args: StreamArgs,
  responseId: string,
  createdAt: number,
  accumulator: ResponsesAccumulator,
  error: Record<string, unknown>
): void {
  send("response.failed", {
    response: {
      ...responseEnvelope(args, responseId, createdAt, "failed", accumulator.currentOutputItems(), undefined),
      usage: accumulator.currentUsage(),
      error: {
        message: typeof error.errorMessage === "string" ? error.errorMessage : "Provider request failed.",
        type: "server_error",
        code: "provider_execution_failed",
      },
    },
  });
}

function streamedItemId(prefix: "msg" | "rs", responseId: string, index: number): string {
  return `${prefix}_${responseId}_${index}`.replace(/[^A-Za-z0-9_-]/g, "_").slice(0, 64);
}
