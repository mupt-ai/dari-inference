import {
  openAIResponsesOutputItem,
  openAIResponsesOutputItems,
  openAIResponsesRouting,
  openAIResponsesUsage,
} from "./openai_responses_output";
import { piMessageToInteractionOutput } from "./pi_output";
import type {
  InteractionOutput,
  InteractionOutputItem,
  InteractionRequest,
  ProviderIdentity,
} from "./types";
import { isRecord } from "../types";
import type { RoutingDecision } from "../types";

type StreamArgs = {
  id: string;
  model: string;
  routing: RoutingDecision;
  events: AsyncIterable<Record<string, unknown>>;
  source: ProviderIdentity;
  request: InteractionRequest;
  conversationId?: string;
  onFinal?: (finalMessage: Record<string, unknown> | null, errored: boolean) => void;
};

type Send = (event: string, value: Record<string, unknown>) => void;

export function responsesSseStream(args: StreamArgs): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  const responseId = `resp_${args.id}`;
  const createdAt = Math.floor(Date.now() / 1000);
  const accumulator = new ResponsesAccumulator(args, responseId);
  let finalized = false;
  let lastMessage: Record<string, unknown> | null = null;
  let errored = false;
  const finalize = (message: Record<string, unknown> | null) => {
    if (finalized) return;
    finalized = true;
    args.onFinal?.(message, errored);
  };

  return new ReadableStream({
    cancel() {
      finalize(lastMessage);
    },
    async start(controller) {
      let sequenceNumber = 0;
      const send: Send = (event, value) => {
        const data = { type: event, ...value, sequence_number: sequenceNumber++ };
        controller.enqueue(encoder.encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`));
      };
      send("response.created", {
        response: responseEnvelope(args, responseId, createdAt, "in_progress", [], undefined),
      });

      let terminalMessage: Record<string, unknown> | null = null;
      try {
        for await (const event of args.events) {
          if (event.type === "done") {
            terminalMessage = isRecord(event.message) ? event.message : null;
            if (!terminalMessage) throw new Error("Provider stream ended without a terminal message.");
            lastMessage = terminalMessage;
            if (terminalMessage.stopReason === "error" || terminalMessage.stopReason === "aborted") {
              errored = true;
              sendFailure(send, args, responseId, createdAt, accumulator, terminalMessage);
              break;
            }
            const output = accumulator.complete(terminalMessage, send);
            send("response.completed", {
              response: responseEnvelope(
                args,
                output.responseId ?? responseId,
                createdAt,
                "completed",
                openAIResponsesOutputItems(output),
                output
              ),
            });
            break;
          }
          if (event.type === "error") {
            errored = true;
            terminalMessage = providerErrorFromEvent(event);
            sendFailure(send, args, responseId, createdAt, accumulator, terminalMessage);
            break;
          }
          accumulator.consume(event, send);
        }
        if (!lastMessage && !errored) {
          errored = true;
          terminalMessage = providerError("Provider stream ended without a terminal event.");
          sendFailure(send, args, responseId, createdAt, accumulator, terminalMessage);
        }
      } catch (error) {
        lastMessage = null;
        errored = true;
        terminalMessage = providerError(error instanceof Error ? error.message : "Provider request failed.");
        sendFailure(send, args, responseId, createdAt, accumulator, terminalMessage);
      } finally {
        controller.close();
        finalize(lastMessage ?? terminalMessage);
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
  private readonly reasoningPartStarted = new Set<number>();
  private readonly reasoningSummaryCompleted = new Set<number>();
  private activeIndex: number | null = null;
  private nextIndex = 0;
  private finalOutput: InteractionOutput | null = null;

  constructor(
    private readonly args: StreamArgs,
    private readonly responseId: string
  ) {}

  consume(event: Record<string, unknown>, send: Send): void {
    const type = event.type;
    if (type === "text_start" || type === "thinking_start" || type === "toolcall_start") {
      const index = this.indexFor(event, streamItemType(type), true);
      this.activate(index, send);
      if (type === "thinking_start") this.ensureReasoning(index, send);
      return;
    }
    if (type === "text_delta" && typeof event.delta === "string" && event.delta) {
      const index = this.indexFor(event, "message");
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
      const index = this.indexFor(event, "reasoning");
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
      const index = this.indexFor(event, streamItemType(type));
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
    const maxIndex = Math.max(terminal.items.length - 1, ...this.items.keys(), -1);
    const items: InteractionOutputItem[] = [];
    for (let index = 0; index <= maxIndex; index += 1) {
      const streamed = this.items.get(index);
      const item = terminal.items[index] ?? streamed;
      if (!item) throw new Error(`Provider stream omitted output item ${index}.`);
      if (streamed && terminal.items[index] && !sameOutputIdentity(streamed, terminal.items[index])) {
        throw new Error(`Provider terminal output changed the identity of output item ${index}.`);
      }
      const reconciled = this.withStreamedId(item, index);
      items[index] = reconciled;
      this.items.set(index, reconciled);
    }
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
    const serialized = openAIResponsesOutputItem(this.finalOutput ?? this.baseOutput(), item, index);
    if (!this.addedIndexes.has(index)) {
      this.addedIndexes.add(index);
      send("response.output_item.added", { output_index: index, item: serialized });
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

  private activate(index: number, send: Send): void {
    if (this.activeIndex !== null && this.activeIndex !== index) this.sendItemDone(this.activeIndex, send);
    this.activeIndex = index;
  }

  private indexFor(
    event: Record<string, unknown>,
    expectedType: InteractionOutputItem["type"],
    startsItem = false
  ): number {
    const explicit = typeof event.contentIndex === "number"
      ? event.contentIndex
      : typeof event.index === "number"
        ? event.index
        : undefined;
    const activeItem = this.activeIndex === null ? undefined : this.items.get(this.activeIndex);
    const activeMatches = !activeItem || activeItem.type === expectedType;
    const index = explicit ?? (!startsItem && this.activeIndex !== null && activeMatches ? this.activeIndex : this.nextIndex);
    this.nextIndex = Math.max(this.nextIndex, index + 1);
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

function streamItemType(type: unknown): InteractionOutputItem["type"] {
  if (type === "text_start" || type === "text_end") return "message";
  if (type === "thinking_start" || type === "thinking_end") return "reasoning";
  return "tool_call";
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
  status: "in_progress" | "completed" | "failed",
  output: Array<Record<string, unknown>>,
  interaction: InteractionOutput | undefined
): Record<string, unknown> {
  return {
    id,
    object: "response",
    created_at: createdAt,
    status,
    model: args.model,
    output,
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

function providerErrorFromEvent(event: Record<string, unknown>): Record<string, unknown> {
  if (isRecord(event.error)) {
    return event.error.stopReason === "error" || event.error.stopReason === "aborted"
      ? event.error
      : providerError(stringValue(event.error.errorMessage) ?? stringValue(event.error.message) ?? "Provider request failed.");
  }
  return providerError(
    stringValue(event.error) ?? stringValue(event.errorMessage) ?? stringValue(event.message) ?? "Provider request failed."
  );
}

function providerError(message: string): Record<string, unknown> {
  return { stopReason: "error", errorMessage: message, content: [] };
}

function streamedItemId(prefix: "msg" | "rs", responseId: string, index: number): string {
  return `${prefix}_${responseId}_${index}`.replace(/[^A-Za-z0-9_-]/g, "_").slice(0, 64);
}

function stringValue(value: unknown): string | undefined {
  return typeof value === "string" && value ? value : undefined;
}
