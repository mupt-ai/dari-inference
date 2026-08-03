import { RouterFrameworkError } from "./framework_error.js";
import { eligibleRouterModels, normalizeRouterModels } from "./framework_models.js";
import {
  anthropicMessageStart,
  anthropicRequest,
  anthropicResponse,
  anthropicStopReason,
  anthropicUsage,
} from "./protocol_anthropic.js";
import {
  openAIChatChunk,
  openAIChatRequest,
  openAIChatResponse,
  openAIStreamDelta,
  openAIUsage,
} from "./protocol_openai_chat.js";
import { encodeProviderContinuationState } from "./continuation_state.js";
import { encodePortableReasoningState } from "./portable_reasoning_state.js";
import { isReasoningEffort, type ReasoningEffort } from "./types.js";
import type {
  CreateRouterOptions,
  LeaseStore,
  Router,
  RouterCandidate,
  RouterCompletion,
  RouterExecutor,
  RouterExecutorResult,
  RouterFinishReason,
  RouterLease,
  RouterProtocol,
  RouterRequest,
  RouterSelection,
  RouterStreamEvent,
  RoutingPolicyDecision,
} from "./framework_types.js";

export function createRouter<Metadata = unknown>(
  options: CreateRouterOptions<Metadata>,
): Router<Metadata> {
  if (
    typeof options.policy !== "function" &&
    (!options.policy || typeof options.policy.select !== "function")
  ) {
    throw new RouterFrameworkError(
      "configuration",
      "policy must be a function or define a select function.",
      "policy_invalid",
    );
  }
  if (options.generateId !== undefined && typeof options.generateId !== "function") {
    throw new RouterFrameworkError(
      "configuration",
      "generateId must be a function.",
      "id_generator_invalid",
    );
  }
  const executors: Record<string, RouterExecutor<Metadata>> = {
    ...(options.runtime === undefined ? {} : { pi: options.runtime }),
    ...(options.executors ?? {}),
  };
  const modelDeclarations = options.models.map((model) =>
    model.executor === undefined ? { ...model, executor: "pi" } : model
  );
  const models = Object.freeze(normalizeRouterModels(modelDeclarations, executors));
  // In-memory lease commitments keyed by request cacheKey. When a policy
  // returns leaseTurnsRemaining > 0, the router serves the same model for
  // subsequent requests sharing the cacheKey without calling the policy
  // again, decrementing the remaining turns each time. Leases dissolve when
  // the leased model is no longer an eligible candidate, when their turns run
  // out, or when they sit unused past LEASE_TTL_MS (abandoned conversations
  // must not accumulate).
  const LEASE_TTL_MS = 30 * 60_000;
  // Default in-memory lease store; callers can inject a persistent store.
  const leaseStore: LeaseStore = options.leaseStore ?? inMemoryLeaseStore();
  const hooks = options.hooks ?? {};
  const fallbackConfig = options.fallback ?? {};
  const idGenerator = options.generateId ?? (() => globalThis.crypto.randomUUID());
  const generateId = (): string => {
    const id = idGenerator();
    if (typeof id !== "string" || !id.trim()) {
      throw new RouterFrameworkError(
        "configuration",
        "generateId must return a non-empty string.",
        "id_generator_invalid",
      );
    }
    return id;
  };

  const selectWithoutLeases = async (
    request: RouterRequest,
    signal: AbortSignal = new AbortController().signal,
  ): Promise<RouterSelection<Metadata>> => {
    throwIfAborted(signal);
    const candidates = eligibleRouterModels(request, models);
    let chosen: RoutingPolicyDecision;
    try {
      chosen = await (typeof options.policy === "function"
        ? options.policy({ request, candidates, signal })
        : options.policy.select({ request, candidates, signal }));
    } catch (error) {
      if (signal.aborted) throw cancelled(signal.reason);
      if (error instanceof RouterFrameworkError) throw error;
      throw new RouterFrameworkError(
        "policy",
        errorMessage(error, "Routing policy failed."),
        "policy_failed",
        undefined,
        { cause: error },
      );
    }
    throwIfAborted(signal);
    return validatePolicyDecision(chosen, candidates);
  };

  // Real serving path: consumes and commits leases keyed by cacheKey. The
  // public select() above never mutates lease state, so callers can inspect
  // decisions (e.g. auto-router thinking traces) without burning selection
  // turns or skipping committed leases.
  const selectWithLeases = async (
    request: RouterRequest,
    signal: AbortSignal,
  ): Promise<RouterSelection<Metadata>> => {
    throwIfAborted(signal);
    const candidates = eligibleRouterModels(request, models);

    // Lease short-circuit: if a prior decision committed turns to a model that
    // is still eligible for this request, serve it without calling the policy.
    const leaseKey = leaseKeyFor(request);
    if (leaseKey !== undefined) {
      await leaseStore.pruneExpired(Date.now());
      const lease = await leaseStore.get(leaseKey);
      if (lease !== undefined) {
        // Defensive expiry check: pruneExpired is advisory and injected
        // stores may not implement it strictly.
        const candidate = lease.expiresAt > Date.now()
          ? candidates.find(
              (item) => item.id === lease.model && item.reasoningEfforts.includes(lease.reasoningEffort),
            )
          : undefined;
        if (candidate !== undefined) {
          const turnsRemaining = lease.turnsRemaining - 1;
          if (turnsRemaining <= 0) await leaseStore.delete(leaseKey);
          else {
            await leaseStore.set(leaseKey, {
              ...lease,
              turnsRemaining,
              expiresAt: Date.now() + LEASE_TTL_MS,
            });
          }
          return {
            decision: {
              selectedModel: candidate.id,
              reasoningEffort: lease.reasoningEffort,
              reason: `Serving committed lease (${turnsRemaining <= 0 ? "final" : `${turnsRemaining} left`}).`,
              ...(turnsRemaining <= 0 ? {} : { leaseTurnsRemaining: turnsRemaining }),
            },
            candidates,
          };
        }
        await leaseStore.delete(leaseKey);
      }
    }

    const selection = await selectWithoutLeases(request, signal);

    // Record a new lease when the policy committed turns and the request
    // carries a cacheKey to correlate subsequent turns.
    if (
      leaseKey !== undefined &&
      selection.decision.leaseTurnsRemaining !== undefined &&
      selection.decision.leaseTurnsRemaining > 0
    ) {
      await leaseStore.set(leaseKey, {
        model: selection.decision.selectedModel,
        reasoningEffort: selection.decision.reasoningEffort,
        turnsRemaining: selection.decision.leaseTurnsRemaining,
        expiresAt: Date.now() + LEASE_TTL_MS,
      });
    }

    return selection;
  };

  const select = (
    request: RouterRequest,
    signal: AbortSignal = new AbortController().signal,
  ): Promise<RouterSelection<Metadata>> => selectWithoutLeases(request, signal);

  const fetch = async (request: Request): Promise<Response> => {
    const protocol = protocolFor(request);
    if (protocol === null) {
      return errorResponse(
        "openai_chat_completions",
        new RouterFrameworkError("not_found", "Not found.", "not_found"),
      );
    }
    if (request.method !== "POST") {
      return Response.json(
        protocol === "anthropic_messages"
          ? {
              type: "error",
              error: { type: "invalid_request_error", message: "Method not allowed. Use POST." },
            }
          : {
              error: {
                message: "Method not allowed. Use POST.",
                type: "invalid_request_error",
                code: "method_not_allowed",
              },
            },
        { status: 405, headers: { Allow: "POST" } },
      );
    }

    const controller = new AbortController();
    const abort = () => controller.abort(request.signal.reason);
    if (request.signal.aborted) abort();
    else request.signal.addEventListener("abort", abort, { once: true });

    let streamOwnsAbortListener = false;
    let lastSelection: RouterSelection<Metadata> | undefined;
    let effectiveSelection: RouterSelection<Metadata> | undefined;
    try {
      const payload = await parseJson(request);
      const normalized = protocol === "openai_chat_completions"
        ? openAIChatRequest(payload)
        : anthropicRequest(payload);
      const selection = await selectWithLeases(normalized, controller.signal);
      lastSelection = selection;
      effectiveSelection = selection; // tracked for onError if fallback throws before assignment
      safeHook(() => hooks.onSelection?.(selection, normalized));
      const model = selection.candidates.find(
        (candidate) => candidate.id === selection.decision.selectedModel,
      )!;
      // eligibleRouterModels guarantees each candidate's default effort is in
      // its (filtered) reasoningEfforts.
      const effectiveEffort = (candidate: RouterCandidate<Metadata>): ReasoningEffort =>
        candidate.reasoningEfforts.includes(selection.decision.reasoningEffort)
          ? selection.decision.reasoningEffort
          : candidate.defaultReasoningEffort;
      const executeWithModel = (
        candidate: RouterCandidate<Metadata>,
      ): Promise<RouterExecutorResult> => {
        const executor = executors[candidate.executor]!;
        return Promise.resolve(executor.execute({
          request: normalized,
          model: candidate,
          decision: {
            ...selection.decision,
            selectedModel: candidate.id,
            reasoningEffort: effectiveEffort(candidate),
          },
          signal: controller.signal,
        }));
      };
      // Streaming executors return lazy iterables whose provider failures
      // only surface on the first pull, so priming belongs inside the
      // fallback-covered region: nothing has been sent to the client yet.
      // Result-shape validation (mode mismatch, malformed completions) lives
      // here for the same reason: a primary that violates the executor
      // contract must retry the fallback candidate and release its lease
      // exactly like an execute or prime failure.
      const startWithModel = async (
        candidate: RouterCandidate<Metadata>,
      ): Promise<StartedExecution> => {
        const attempt = await executeWithModel(candidate);
        if (normalized.stream) {
          if (attempt.type !== "stream") {
            throw new RouterFrameworkError(
              "executor",
              `Executor '${candidate.executor}' returned a non-streaming result for a streaming request.`,
              "executor_mode_mismatch",
            );
          }
          return { type: "stream", primed: await primeStream(attempt.events, controller) };
        }
        if (attempt.type !== "complete") {
          await closeAsyncIterable(attempt.events);
          throw new RouterFrameworkError(
            "executor",
            `Executor '${candidate.executor}' returned a stream for a non-streaming request.`,
            "executor_mode_mismatch",
          );
        }
        validateCompletion(attempt.output);
        return { type: "complete", output: attempt.output };
      };
      let started: StartedExecution;
      let executedModel = model;
      try {
        started = await startWithModel(model);
      } catch (error) {
        if (controller.signal.aborted) throw cancelled(controller.signal.reason);
        const startError = executorStartError(error, model.executor);
        // Pure cancellation keeps the lease: the user aborted, the model did
        // not fail.
        if (startError.kind === "cancelled") throw startError;
        // The primary failed for real, so any lease pinning it is dropped
        // right now — before the fallback attempt — so no subsequent outcome
        // (fallback success, fallback failure, or an abort arriving
        // mid-fallback) leaves later same-cacheKey turns short-circuiting to
        // a model we know failed.
        const leaseKey = leaseKeyFor(normalized);
        if (leaseKey !== undefined) await leaseStore.delete(leaseKey);
        // Fallback: try a different model if configured and available.
        const fallback = fallbackCandidate(selection, model, fallbackConfig);
        if (fallback === undefined) throw startError;
        try {
          started = await startWithModel(fallback);
        } catch (fallbackError) {
          if (controller.signal.aborted) throw cancelled(controller.signal.reason);
          throw executorStartError(fallbackError, fallback.executor);
        }
        executedModel = fallback;
        // The served selection must describe what actually happened: the
        // reason states the fallback (preserving the policy's original
        // reasoning for context), and leaseTurnsRemaining is dropped — the
        // lease was deleted above, so no payload or hook may observe a
        // commitment that no longer exists.
        effectiveSelection = {
          ...selection,
          decision: {
            selectedModel: fallback.id,
            reasoningEffort: effectiveEffort(fallback),
            reason: `Fell back to '${fallback.id}' after executor for '${selection.decision.selectedModel}' failed. Original reason: ${selection.decision.reason}`,
          },
        };
      }

      if (started.type === "stream") {
        const primedStream = started.primed;
        try {
          throwIfAborted(controller.signal);
          const response = streamResponse({
            protocol,
            id: generateId(),
            model: executedModel.id,
            selection: effectiveSelection!,
            primed: primedStream,
            controller,
            headers: selectionHeaders(effectiveSelection!),
            onClose: () => request.signal.removeEventListener("abort", abort),
            // Mirrors the start-failure lease drop above for failures that
            // arrive after the Response is already streaming: a mid-stream
            // provider or contract failure releases the lease so later
            // same-cacheKey turns re-consult the policy instead of
            // short-circuiting back to the model that just failed. Client
            // aborts and reader cancels never reach this callback. The store
            // may be async and stream teardown must not stall or corrupt on
            // it, so the delete is fired without awaiting and store failures
            // are swallowed — worst case the lease dies via turns/TTL.
            onStreamFailure: () => {
              const streamLeaseKey = leaseKeyFor(normalized);
              if (streamLeaseKey === undefined) return;
              try {
                void Promise.resolve(leaseStore.delete(streamLeaseKey)).catch(() => {});
              } catch {
                // A synchronously throwing store gets the same posture as an
                // async rejection: teardown proceeds, the lease expires later.
              }
            },
            onStreamClose: hooks.onStreamClose
              ? (completion, error) => hooks.onStreamClose!(completion, effectiveSelection ?? selection, error)
              : undefined,
          });
          streamOwnsAbortListener = true;
          return response;
        } catch (error) {
          await closeAsyncIterator(primedStream.iterator);
          throw error;
        }
      }
      throwIfAborted(controller.signal);
      const id = generateId();
      const headers = selectionHeaders(effectiveSelection!);
      const output = started.output;
      safeHook(() => hooks.onCompletion?.(output, effectiveSelection!));
      return Response.json(
        protocol === "openai_chat_completions"
          ? openAIChatResponse({ id, model: executedModel.id, output, selection: effectiveSelection! })
          : anthropicResponse({ id, model: executedModel.id, output, selection: effectiveSelection! }),
        { headers },
      );
    } catch (error) {
      const normalizedError = request.signal.aborted
        ? cancelled(request.signal.reason)
        : normalizeError(error);
      const errorSelection = effectiveSelection ?? lastSelection;
      if (errorSelection !== undefined) {
        safeHook(() => hooks.onError?.(normalizedError, errorSelection));
      }
      return errorResponse(
        protocol,
        normalizedError,
      );
    } finally {
      if (!streamOwnsAbortListener) request.signal.removeEventListener("abort", abort);
    }
  };

  return { models, select, fetch };
}

type PrimedStream = {
  first: RouterStreamEvent;
  iterator: AsyncIterator<RouterStreamEvent>;
};

// An executor result that already passed mode and shape validation and, for
// streams, priming — i.e. everything covered by the fallback/lease-drop
// region.
type StartedExecution =
  | { type: "stream"; primed: PrimedStream }
  | { type: "complete"; output: RouterCompletion };

async function primeStream(
  events: AsyncIterable<RouterStreamEvent>,
  controller: AbortController,
): Promise<PrimedStream> {
  let iterator: AsyncIterator<RouterStreamEvent> | undefined;
  let first: IteratorResult<RouterStreamEvent>;
  try {
    iterator = events[Symbol.asyncIterator]();
    throwIfAborted(controller.signal);
    first = await iterator.next();
  } catch (error) {
    if (iterator !== undefined) await closeAsyncIterator(iterator);
    if (controller.signal.aborted) throw cancelled(controller.signal.reason);
    if (error instanceof RouterFrameworkError) throw error;
    throw new RouterFrameworkError(
      "executor",
      errorMessage(error, "Executor stream failed before its first event."),
      "stream_setup_failed",
      undefined,
      { cause: error },
    );
  }
  if (controller.signal.aborted) {
    await closeAsyncIterator(iterator);
    throw cancelled(controller.signal.reason);
  }
  if (first.done) {
    // The provider stream already completed, so closing the iterator is
    // enough; aborting the shared controller here would poison a fallback
    // attempt and misreport this contract failure as a cancellation.
    await closeAsyncIterator(iterator);
    throw new RouterFrameworkError(
      "executor",
      "Executor stream ended without a terminal event.",
      "stream_empty",
    );
  }
  try {
    validateStreamEvent(first.value);
    if (
      first.value.type !== "text_delta" &&
      first.value.type !== "tool_call_start" &&
      first.value.type !== "hosted_tool_call" &&
      first.value.type !== "reasoning_delta" &&
      first.value.type !== "reasoning_end" &&
      first.value.type !== "finish"
    ) {
      throw streamContract("Executor stream must start with text, reasoning, a tool call, or finish.");
    }
  } catch (error) {
    await closeAsyncIterator(iterator);
    throw error;
  }
  return { first: first.value, iterator };
}

function streamResponse<Metadata>(args: {
  protocol: RouterProtocol;
  id: string;
  model: string;
  selection: RouterSelection<Metadata>;
  primed: PrimedStream;
  controller: AbortController;
  headers: HeadersInit;
  onClose: () => void;
  // Fired once, at failure-classification time, when the stream dies from a
  // genuine provider/contract failure (never on client abort or reader
  // cancel). Must not throw and must not need awaiting.
  onStreamFailure?: () => void;
  onStreamClose?: (
    completion: RouterCompletion | null,
    error: RouterFrameworkError | null,
  ) => void;
}): Response {
  const encoder = new TextEncoder();
  const created = Math.floor(Date.now() / 1000);
  let cancelledByReader = false;
  let finalized = false;
  let finished = false;
  let emitted = false;
  let firstEvent: RouterStreamEvent | undefined = args.primed.first;
  let streamCompletion: RouterCompletion | null = null;
  let streamError: RouterFrameworkError | null = null;
  let streamController: ReadableStreamDefaultController<Uint8Array>;

  const sequenceIndexes = new Map<number, "text" | "tool" | "reasoning">();
  const anthropicState: AnthropicStreamState = {
    openBlocks: new Map(),
    pendingTools: new Map(),
    pendingToolOrder: [],
    nextWireIndex: 0,
  };
  const openAIToolIndexes = new Map<number, number>();
  let nextOpenAIToolIndex = 0;
  let nextOpenAIReasoningIndex = 0;
  let enqueuedFrames = 0;
  const sendOpenAI = (value: Record<string, unknown> | "[DONE]") => {
    if (!cancelledByReader) {
      const data = value === "[DONE]" ? value : JSON.stringify(value);
      streamController.enqueue(encoder.encode(`data: ${data}\n\n`));
      enqueuedFrames += 1;
    }
  };
  const sendAnthropic = (event: string, value: Record<string, unknown>) => {
    if (!cancelledByReader) {
      streamController.enqueue(
        encoder.encode(`event: ${event}\ndata: ${JSON.stringify(value)}\n\n`),
      );
      enqueuedFrames += 1;
    }
  };

  const processEvent = (event: RouterStreamEvent) => {
    validateStreamEvent(event);
    if (finished) throw streamContract("Executor emitted an event after finish.");
    if (event.type === "finish") {
      if ([...sequenceIndexes.values()].includes("tool")) {
        throw streamContract("Executor finished with an open tool call.");
      }
      if ([...sequenceIndexes.values()].includes("reasoning")) {
        throw streamContract("Executor finished with an open reasoning block.");
      }
      finished = true;
      streamCompletion = {
        content: [],
        finishReason: event.finishReason,
        ...(event.usage === undefined ? {} : { usage: event.usage }),
      };
      closeAnthropicTextBlocks(anthropicState, sendAnthropic);
      if (args.protocol === "openai_chat_completions") {
        sendOpenAI(openAIChatChunk({
          id: args.id,
          created,
          model: args.model,
          delta: {},
          finishReason: event.finishReason,
        }));
        if (event.usage !== undefined) {
          // Match OpenAI: usage arrives in a separate final chunk with an
          // empty choices array.
          sendOpenAI({
            ...openAIChatChunk({
              id: args.id,
              created,
              model: args.model,
              delta: {},
              finishReason: null,
            }),
            choices: [],
            usage: openAIUsage(event.usage),
          });
        }
      } else {
        sendAnthropic("message_delta", {
          type: "message_delta",
          delta: {
            stop_reason: anthropicStopReason(event.finishReason),
            stop_sequence: null,
          },
          usage: anthropicUsage(event.usage),
        });
      }
      return;
    }

    emitted = true;
    validateStreamSequence(event, sequenceIndexes);
    if (args.protocol === "openai_chat_completions") {
      if (event.type === "tool_call_start" || event.type === "hosted_tool_call") {
        openAIToolIndexes.set(event.index, nextOpenAIToolIndex++);
      }
      if (event.type === "reasoning_end") {
        if (event.continuation !== undefined) {
          const delta = openAIStreamDelta(event, undefined, nextOpenAIReasoningIndex++);
          if (delta !== null) {
            sendOpenAI(openAIChatChunk({
              id: args.id,
              created,
              model: args.model,
              delta,
              finishReason: null,
            }));
          }
        }
        return;
      }
      const toolCallIndex =
        event.type === "tool_call_start" ||
        event.type === "tool_call_delta" ||
        event.type === "hosted_tool_call"
          ? openAIToolIndexes.get(event.index)
          : undefined;
      const delta = openAIStreamDelta(event, toolCallIndex);
      if (delta !== null) {
        sendOpenAI(openAIChatChunk({
          id: args.id,
          created,
          model: args.model,
          delta,
          finishReason: null,
        }));
      }
      return;
    }
    sendAnthropicEvent(event, anthropicState, sendAnthropic);
  };

  const finalize = async () => {
    if (finalized) return;
    finalized = true;
    await closeAsyncIterator(args.primed.iterator);
    args.onClose();
    const onStreamClose = args.onStreamClose;
    if (onStreamClose !== undefined) {
      safeHook(() => onStreamClose(streamCompletion, streamError));
    }
    if (cancelledByReader) return;
    if (finished && streamError === null) {
      if (args.protocol === "openai_chat_completions") sendOpenAI("[DONE]");
      else sendAnthropic("message_stop", { type: "message_stop" });
    }
    streamController.close();
  };

  // Pull-based pump: one executor event per consumer pull, so slow readers
  // exert backpressure on the upstream provider instead of buffering the
  // whole response.
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      streamController = controller;
      if (args.protocol === "openai_chat_completions") {
        sendOpenAI(openAIChatChunk({
          id: args.id,
          created,
          model: args.model,
          delta: { role: "assistant" },
          finishReason: null,
          selection: args.selection,
        }));
      } else {
        sendAnthropic("message_start", anthropicMessageStart({
          id: args.id,
          model: args.model,
          selection: args.selection,
        }));
      }
    },
    async pull() {
      if (finalized) return;
      // Advance the executor until at least one SSE frame is enqueued: some
      // events (tool_call_end, buffered pending tools) emit nothing, and a
      // pull that enqueues nothing would stall the stream.
      const target = enqueuedFrames + 1;
      try {
        while (!finalized && enqueuedFrames < target) {
          if (args.controller.signal.aborted) {
            await finalize();
            return;
          }
          let event: RouterStreamEvent;
          if (firstEvent !== undefined) {
            event = firstEvent;
            firstEvent = undefined;
          } else {
            const next = await args.primed.iterator.next();
            if (finalized) return;
            if (args.controller.signal.aborted) {
              await finalize();
              return;
            }
            if (next.done) {
              if (!finished) {
                throw streamContract(
                  emitted
                    ? "Executor stream ended without a finish event."
                    : "Executor stream ended without output or a finish event.",
                );
              }
              await finalize();
              return;
            }
            event = next.value;
          }
          processEvent(event);
        }
      } catch (error) {
        if (finalized) return;
        streamError = error instanceof RouterFrameworkError
          ? error
          : streamContract(errorMessage(error, "Executor stream failed."));
        if (!args.controller.signal.aborted) {
          // An un-aborted controller here means the failure is the model's
          // (provider error or stream-contract violation), not a client
          // abort or reader cancel — both of those abort the controller
          // before the pump observes them. Drop the lease now, at
          // classification time, exactly like the start-failure path.
          args.onStreamFailure?.();
          const message = errorMessage(error, "Executor stream failed.");
          if (args.protocol === "openai_chat_completions") {
            sendOpenAI({
              error: {
                message,
                type: "server_error",
                code: error instanceof RouterFrameworkError ? error.code : "stream_failed",
              },
            });
          } else {
            sendAnthropic("error", {
              type: "error",
              error: { type: "api_error", message },
            });
          }
        }
        // Stop the provider request from burning tokens once the stream is
        // dead; client aborts and reader cancels already do this.
        args.controller.abort(streamError);
        await finalize();
      }
    },
    async cancel(reason) {
      cancelledByReader = true;
      args.controller.abort(reason);
      await finalize();
    },
  });

  return new Response(body, {
    headers: {
      ...Object.fromEntries(new Headers(args.headers)),
      "Content-Type": "text/event-stream",
      "Cache-Control": "no-cache",
      Connection: "keep-alive",
    },
  });
}

type AnthropicStreamBlock = {
  kind: "text" | "tool" | "reasoning";
  wireIndex: number;
};

type AnthropicPendingTool = {
  id: string;
  name: string;
  deltas: string[];
  ended: boolean;
};

type AnthropicStreamState = {
  openBlocks: Map<number, AnthropicStreamBlock>;
  pendingTools: Map<number, AnthropicPendingTool>;
  pendingToolOrder: Array<{
    normalizedIndex: number;
    tool: AnthropicPendingTool;
  }>;
  nextWireIndex: number;
};

function sendAnthropicEvent(
  event: Exclude<RouterStreamEvent, { type: "finish" }>,
  state: AnthropicStreamState,
  send: (event: string, value: Record<string, unknown>) => void,
): void {
  if (event.type === "hosted_tool_call") {
    throw new RouterFrameworkError(
      "configuration",
      "Hosted tool calls are not representable on the anthropic_messages protocol; route hosted-tool models over the OpenAI protocol.",
      "hosted_tool_call_unrepresentable",
    );
  }
  if (event.type === "text_delta") {
    closeAnthropicTextBlocks(state, send, event.index);
    if ([...state.openBlocks.values()].some((block) => block.kind === "tool")) {
      throw streamContract("Anthropic text cannot interleave with an open tool call.");
    }
    if (hasOpenAnthropicReasoning(state, event.index)) {
      throw streamContract("Anthropic text cannot interleave with an open thinking block.");
    }
    let block = state.openBlocks.get(event.index);
    if (block === undefined) {
      block = { kind: "text", wireIndex: state.nextWireIndex++ };
      state.openBlocks.set(event.index, block);
      send("content_block_start", {
        type: "content_block_start",
        index: block.wireIndex,
        content_block: { type: "text", text: "" },
      });
    }
    send("content_block_delta", {
      type: "content_block_delta",
      index: block.wireIndex,
      delta: { type: "text_delta", text: event.delta },
    });
    return;
  }
  if (event.type === "reasoning_delta") {
    closeAnthropicTextBlocks(state, send, event.index);
    if ([...state.openBlocks.values()].some((block) => block.kind === "tool")) {
      throw streamContract("Anthropic reasoning cannot interleave with an open tool call.");
    }
    if (hasOpenAnthropicReasoning(state, event.index)) {
      throw streamContract("Anthropic thinking blocks cannot interleave with each other.");
    }
    let block = state.openBlocks.get(event.index);
    if (block === undefined) {
      block = { kind: "reasoning", wireIndex: state.nextWireIndex++ };
      state.openBlocks.set(event.index, block);
      send("content_block_start", {
        type: "content_block_start",
        index: block.wireIndex,
        content_block: { type: "thinking", thinking: "", signature: "" },
      });
    }
    send("content_block_delta", {
      type: "content_block_delta",
      index: block.wireIndex,
      delta: { type: "thinking_delta", thinking: event.delta },
    });
    return;
  }
  if (event.type === "reasoning_end") {
    const block = state.openBlocks.get(event.index);
    if (block !== undefined && block.kind !== "reasoning") {
      throw streamContract(`Anthropic stream index ${event.index} is a ${block.kind} block, not reasoning.`);
    }
    if (event.redacted === true) {
      // Redacted thinking has no streamable content: emit the complete block
      // at once. SDK accumulators apply signature_delta to .signature, which
      // would leave data empty and fail replay.
      if (block !== undefined) {
        throw streamContract("Anthropic redacted thinking cannot follow streamed thinking deltas.");
      }
      const wireIndex = state.nextWireIndex++;
      send("content_block_start", {
        type: "content_block_start",
        index: wireIndex,
        content_block: {
          type: "redacted_thinking",
          data: reasoningEnvelope(event, wireIndex),
        },
      });
      stopAnthropicBlock(send, wireIndex);
      return;
    }
    let wireIndex: number;
    if (block === undefined) {
      // Empty thinking with no prior reasoning_delta: open and immediately
      // close a block so the content-block shape matches non-streaming
      // output.
      wireIndex = state.nextWireIndex++;
      send("content_block_start", {
        type: "content_block_start",
        index: wireIndex,
        content_block: { type: "thinking", thinking: "", signature: "" },
      });
    } else {
      wireIndex = block.wireIndex;
      state.openBlocks.delete(event.index);
    }
    // Every thinking block gets a signature: the provider continuation when
    // one exists, otherwise a portable envelope so the block replays through
    // the request parser.
    send("content_block_delta", {
      type: "content_block_delta",
      index: wireIndex,
      delta: { type: "signature_delta", signature: reasoningEnvelope(event, wireIndex) },
    });
    stopAnthropicBlock(send, wireIndex);
    return;
  }
  if (event.type === "tool_call_start") {
    closeAnthropicTextBlocks(state, send);
    if (hasOpenAnthropicReasoning(state)) {
      throw streamContract("Anthropic tool calls cannot interleave with an open thinking block.");
    }
    if (activeAnthropicTool(state) !== undefined) {
      const pending = {
        id: event.id,
        name: event.name,
        deltas: [],
        ended: false,
      };
      state.pendingTools.set(event.index, pending);
      state.pendingToolOrder.push({ normalizedIndex: event.index, tool: pending });
      return;
    }
    startAnthropicTool(state, send, event.index, event.id, event.name);
    return;
  }

  const block = state.openBlocks.get(event.index);
  if (block?.kind === "tool") {
    if (event.type === "tool_call_delta") {
      sendAnthropicToolDelta(send, block.wireIndex, event.delta);
      return;
    }
    state.openBlocks.delete(event.index);
    stopAnthropicBlock(send, block.wireIndex);
    flushPendingAnthropicTools(state, send);
    return;
  }

  const pending = state.pendingTools.get(event.index);
  if (pending === undefined) {
    throw streamContract(`Anthropic stream index ${event.index} has no open tool call.`);
  }
  if (event.type === "tool_call_delta") {
    pending.deltas.push(event.delta);
  } else {
    pending.ended = true;
    state.pendingTools.delete(event.index);
  }
}

function activeAnthropicTool(
  state: AnthropicStreamState,
): [number, AnthropicStreamBlock] | undefined {
  return [...state.openBlocks].find(([, block]) => block.kind === "tool");
}

function hasOpenAnthropicReasoning(
  state: AnthropicStreamState,
  exceptIndex?: number,
): boolean {
  return [...state.openBlocks].some(
    ([index, block]) => block.kind === "reasoning" && index !== exceptIndex,
  );
}

function reasoningEnvelope(
  event: Extract<RouterStreamEvent, { type: "reasoning_end" }>,
  wireIndex: number,
): string {
  return event.continuation
    ? encodeProviderContinuationState(event.continuation)
    : encodePortableReasoningState({
        ...(event.source === undefined ? {} : { source: event.source }),
        itemId: event.itemId ?? `reasoning_${wireIndex}`,
      });
}

function startAnthropicTool(
  state: AnthropicStreamState,
  send: (event: string, value: Record<string, unknown>) => void,
  normalizedIndex: number,
  id: string,
  name: string,
): AnthropicStreamBlock {
  const block = { kind: "tool" as const, wireIndex: state.nextWireIndex++ };
  state.openBlocks.set(normalizedIndex, block);
  send("content_block_start", {
    type: "content_block_start",
    index: block.wireIndex,
    content_block: { type: "tool_use", id, name, input: {} },
  });
  return block;
}

function sendAnthropicToolDelta(
  send: (event: string, value: Record<string, unknown>) => void,
  wireIndex: number,
  delta: string,
): void {
  send("content_block_delta", {
    type: "content_block_delta",
    index: wireIndex,
    delta: { type: "input_json_delta", partial_json: delta },
  });
}

function stopAnthropicBlock(
  send: (event: string, value: Record<string, unknown>) => void,
  wireIndex: number,
): void {
  send("content_block_stop", { type: "content_block_stop", index: wireIndex });
}

function flushPendingAnthropicTools(
  state: AnthropicStreamState,
  send: (event: string, value: Record<string, unknown>) => void,
): void {
  let entry = state.pendingToolOrder.shift();
  while (entry !== undefined) {
    const { normalizedIndex, tool } = entry;
    if (state.pendingTools.get(normalizedIndex) === tool) {
      state.pendingTools.delete(normalizedIndex);
    }
    const block = startAnthropicTool(
      state,
      send,
      normalizedIndex,
      tool.id,
      tool.name,
    );
    for (const delta of tool.deltas) {
      sendAnthropicToolDelta(send, block.wireIndex, delta);
    }
    if (!tool.ended) return;
    state.openBlocks.delete(normalizedIndex);
    stopAnthropicBlock(send, block.wireIndex);
    entry = state.pendingToolOrder.shift();
  }
}

function closeAnthropicTextBlocks(
  state: AnthropicStreamState,
  send: (event: string, value: Record<string, unknown>) => void,
  exceptIndex?: number,
): void {
  for (const [normalizedIndex, block] of state.openBlocks) {
    if (block.kind !== "text" || normalizedIndex === exceptIndex) continue;
    stopAnthropicBlock(send, block.wireIndex);
    state.openBlocks.delete(normalizedIndex);
  }
}

function validateStreamSequence(
  event: Exclude<RouterStreamEvent, { type: "finish" }>,
  openIndexes: Map<number, "text" | "tool" | "reasoning">,
): void {
  const current = openIndexes.get(event.index);
  if (event.type === "text_delta") {
    if (current === "tool" || current === "reasoning") throw streamContract(`Stream index ${event.index} is already a ${current} block.`);
    if (current === undefined) openIndexes.set(event.index, "text");
    return;
  }
  if (event.type === "reasoning_delta") {
    if (current === "tool" || current === "text") throw streamContract(`Stream index ${event.index} is already a ${current} block.`);
    if (current === undefined) openIndexes.set(event.index, "reasoning");
    return;
  }
  if (event.type === "reasoning_end") {
    if (current === "text" || current === "tool") throw streamContract(`Stream index ${event.index} is already a ${current} block.`);
    if (current === "reasoning") openIndexes.delete(event.index);
    // If current is undefined, reasoning_end opens and immediately closes a
    // reasoning block (empty or redacted thinking with no prior delta).
    return;
  }
  if (event.type === "tool_call_start") {
    if (current !== undefined) throw streamContract(`Stream index ${event.index} is already in use.`);
    openIndexes.set(event.index, "tool");
    return;
  }
  if (event.type === "hosted_tool_call") {
    // Hosted tool calls arrive complete: the event opens and closes its
    // block, so the index only needs to be unused.
    if (current !== undefined) throw streamContract(`Stream index ${event.index} is already in use.`);
    return;
  }
  if (current !== "tool") {
    throw streamContract(`Stream index ${event.index} has no open tool call.`);
  }
  if (event.type === "tool_call_end") openIndexes.delete(event.index);
}

function validateStreamEvent(event: RouterStreamEvent): void {
  if (!event || typeof event !== "object" || typeof event.type !== "string") {
    throw streamContract("Executor emitted an invalid stream event.");
  }
  if (event.type === "finish") {
    validateFinishReason(event.finishReason);
    if (event.usage !== undefined) validateUsage(event.usage);
    return;
  }
  if (!Number.isSafeInteger(event.index) || event.index < 0) {
    throw streamContract("Executor stream event index must be a non-negative integer.");
  }
  if (event.type === "text_delta" || event.type === "tool_call_delta" || event.type === "reasoning_delta") {
    if (typeof event.delta !== "string" || event.delta.length === 0) {
      throw streamContract("Executor stream deltas must be non-empty strings.");
    }
    return;
  }
  if (event.type === "tool_call_start") {
    if (
      typeof event.id !== "string" || !event.id.trim() ||
      typeof event.name !== "string" || !event.name.trim()
    ) {
      throw streamContract("Executor tool-call starts require non-empty id and name.");
    }
    return;
  }
  if (event.type === "hosted_tool_call") {
    if (
      typeof event.id !== "string" || event.id.length === 0 ||
      event.tool !== "web_search" ||
      event.providerType !== "web_search_call" ||
      typeof event.payload !== "object" || event.payload === null || Array.isArray(event.payload)
    ) {
      throw streamContract("Executor hosted tool calls require id, tool, providerType, and payload.");
    }
    return;
  }
  if (event.type !== "tool_call_end" && event.type !== "reasoning_end") {
    throw streamContract(`Executor emitted unsupported stream event '${String((event as { type: unknown }).type)}'.`);
  }
}

function validateCompletion(output: RouterCompletion): void {
  if (!output || typeof output !== "object" || !Array.isArray(output.content)) {
    throw new RouterFrameworkError(
      "executor",
      "Executor returned an invalid completion.",
      "executor_output_invalid",
    );
  }
  validateFinishReason(output.finishReason, completionContract);
  if (output.usage !== undefined) validateUsage(output.usage, completionContract);
  for (const item of output.content) {
    if (
      item && typeof item === "object" && (
        (item.type === "text" && typeof item.text === "string") ||
        (
          item.type === "reasoning" &&
          typeof item.text === "string" &&
          (item.redacted === undefined || typeof item.redacted === "boolean") &&
          (item.source === undefined || (
            typeof item.source.provider === "string" &&
            typeof item.source.api === "string" &&
            typeof item.source.model === "string"
          )) &&
          (item.continuation === undefined || (
            typeof item.continuation === "object" && item.continuation !== null
          ))
        ) ||
        (
          item.type === "tool_call" &&
          typeof item.id === "string" && item.id.length > 0 &&
          typeof item.name === "string" && item.name.length > 0 &&
          (typeof item.arguments === "string" || (
            typeof item.arguments === "object" && item.arguments !== null && !Array.isArray(item.arguments)
          ))
        ) ||
        (
          item.type === "hosted_tool_call" &&
          typeof item.id === "string" && item.id.length > 0 &&
          item.tool === "web_search" &&
          item.providerType === "web_search_call" &&
          typeof item.payload === "object" && item.payload !== null && !Array.isArray(item.payload)
        )
      )
    ) continue;
    throw new RouterFrameworkError(
      "executor",
      "Executor returned an invalid completion content item.",
      "executor_output_invalid",
    );
  }
}

function validateFinishReason(
  value: unknown,
  contractError: (message: string) => RouterFrameworkError = streamContract,
): asserts value is RouterFinishReason {
  if (value !== "stop" && value !== "length" && value !== "tool_calls") {
    throw contractError("Executor returned an invalid finish reason.");
  }
}

function validateUsage(
  usage: NonNullable<RouterCompletion["usage"]>,
  contractError: (message: string) => RouterFrameworkError = streamContract,
): void {
  if (!usage || typeof usage !== "object") {
    throw contractError("Executor usage must be an object.");
  }
  for (const [name, value, required] of [
    ["inputTokens", usage.inputTokens, true],
    ["outputTokens", usage.outputTokens, true],
    ["cacheReadTokens", usage.cacheReadTokens, false],
    ["cacheWriteTokens", usage.cacheWriteTokens, false],
    ["totalTokens", usage.totalTokens, false],
  ] as const) {
    if ((required && value === undefined) || (
      value !== undefined && (!Number.isSafeInteger(value) || value < 0)
    )) {
      throw contractError(
        `Executor usage ${name} must be ${required ? "a" : "an optional"} non-negative integer.`,
      );
    }
  }
}

function validatePolicyDecision<Metadata>(
  value: RoutingPolicyDecision,
  candidates: readonly RouterCandidate<Metadata>[],
): RouterSelection<Metadata> {
  if (!value || typeof value !== "object" || typeof value.model !== "string") {
    throw new RouterFrameworkError(
      "policy",
      "Routing policy returned an invalid decision.",
      "policy_invalid_decision",
    );
  }
  const candidate = candidates.find((item) => item.id === value.model);
  if (candidate === undefined) {
    throw new RouterFrameworkError(
      "policy",
      `Routing policy selected unconfigured or ineligible model '${value.model}'.`,
      "policy_invalid_model",
    );
  }
  const reasoningEffort = value.reasoningEffort ?? candidate.defaultReasoningEffort;
  if (!isReasoningEffort(reasoningEffort) || !candidate.reasoningEfforts.includes(reasoningEffort)) {
    throw new RouterFrameworkError(
      "policy",
      `Routing policy selected unsupported reasoning effort '${String(reasoningEffort)}' for '${candidate.id}'.`,
      "policy_invalid_reasoning_effort",
    );
  }
  const reason = typeof value.reason === "string" && value.reason.trim()
    ? value.reason.trim()
    : `Routing policy selected ${candidate.id}/${reasoningEffort}.`;
  const leaseTurnsRemaining = value.leaseTurnsRemaining;
  if (leaseTurnsRemaining !== undefined && (
    typeof leaseTurnsRemaining !== "number" ||
    !Number.isInteger(leaseTurnsRemaining) ||
    leaseTurnsRemaining < 0
  )) {
    throw new RouterFrameworkError(
      "policy",
      `Routing policy returned invalid leaseTurnsRemaining '${String(leaseTurnsRemaining)}'.`,
      "policy_invalid_lease_turns",
    );
  }
  return {
    decision: {
      selectedModel: candidate.id,
      reasoningEffort,
      reason,
      ...(leaseTurnsRemaining === undefined ? {} : { leaseTurnsRemaining }),
    },
    candidates,
    ...(value.details === undefined ? {} : { policyDetails: value.details }),
  };
}

function protocolFor(request: Request): RouterProtocol | null {
  const path = new URL(request.url).pathname.replace(/\/+$/, "");
  if (path === "/v1/chat/completions" || path === "/chat/completions") {
    return "openai_chat_completions";
  }
  if (path === "/v1/messages" || path === "/messages") return "anthropic_messages";
  return null;
}

async function parseJson(request: Request): Promise<unknown> {
  try {
    return await request.json();
  } catch (error) {
    throw new RouterFrameworkError(
      "invalid_request",
      "Request body is not valid JSON.",
      "invalid_json",
      undefined,
      { cause: error },
    );
  }
}

function selectionHeaders<Metadata>(selection: RouterSelection<Metadata>): Headers {
  return new Headers({
    "X-Router-Selected-Model": selection.decision.selectedModel,
    "X-Router-Reasoning-Effort": selection.decision.reasoningEffort,
  });
}

function errorResponse(protocol: RouterProtocol, error: RouterFrameworkError): Response {
  if (protocol === "anthropic_messages") {
    return Response.json(
      {
        type: "error",
        error: {
          type: error.status >= 500 ? "api_error" : "invalid_request_error",
          message: error.message,
        },
      },
      { status: error.status },
    );
  }
  return Response.json(
    {
      error: {
        message: error.message,
        type: error.status >= 500 ? "server_error" : "invalid_request_error",
        code: error.code,
        ...(error.param === undefined ? {} : { param: error.param }),
      },
    },
    { status: error.status },
  );
}

function fallbackCandidate<Metadata>(
  selection: RouterSelection<Metadata>,
  primary: RouterCandidate<Metadata>,
  config: { enabled?: boolean; requiresDifferentProvider?: boolean },
): RouterCandidate<Metadata> | undefined {
  if (!config.enabled) return undefined;
  return selection.candidates.find((candidate) => {
    if (candidate.id === primary.id) return false;
    if (config.requiresDifferentProvider && candidate.provider === primary.provider) return false;
    return true;
  });
}

// Protocol adapters normalize empty cache keys away, but programmatic
// callers can still pass "": treat it as no cache key so unrelated requests
// never share a lease bucket.
function leaseKeyFor(request: RouterRequest): string | undefined {
  return request.cacheKey !== undefined && request.cacheKey.trim()
    ? request.cacheKey
    : undefined;
}

function inMemoryLeaseStore(): LeaseStore {
  const leases = new Map<string, RouterLease>();
  return {
    get: (cacheKey) => leases.get(cacheKey),
    set: (cacheKey, lease) => {
      leases.set(cacheKey, lease);
    },
    delete: (cacheKey) => {
      leases.delete(cacheKey);
    },
    pruneExpired: (nowMs) => {
      for (const [cacheKey, lease] of leases) {
        if (lease.expiresAt <= nowMs) leases.delete(cacheKey);
      }
    },
  };
}

function executorStartError(error: unknown, executor: string): RouterFrameworkError {
  if (error instanceof RouterFrameworkError) return error;
  return new RouterFrameworkError(
    "executor",
    errorMessage(error, `Executor '${executor}' failed to start.`),
    "executor_setup_failed",
    undefined,
    { cause: error },
  );
}

function safeHook(run: () => void): void {
  try {
    run();
  } catch {
    // Hooks are fire-and-forget; a throwing hook must never affect the
    // request or stream.
  }
}

function normalizeError(error: unknown): RouterFrameworkError {
  if (error instanceof RouterFrameworkError) return error;
  return new RouterFrameworkError(
    "configuration",
    errorMessage(error, "Internal router error."),
    "internal_error",
    undefined,
    { cause: error },
  );
}

function completionContract(message: string): RouterFrameworkError {
  return new RouterFrameworkError("executor", message, "executor_output_invalid");
}

function streamContract(message: string): RouterFrameworkError {
  return new RouterFrameworkError("executor", message, "stream_invalid");
}

function cancelled(reason: unknown): RouterFrameworkError {
  return new RouterFrameworkError(
    "cancelled",
    errorMessage(reason, "Request cancelled."),
    "request_cancelled",
  );
}

function throwIfAborted(signal: AbortSignal): void {
  if (signal.aborted) throw cancelled(signal.reason);
}

async function closeAsyncIterable(iterable: AsyncIterable<unknown>): Promise<void> {
  try {
    await closeAsyncIterator(iterable[Symbol.asyncIterator]());
  } catch {
    // Cleanup errors must not replace the mode mismatch.
  }
}

async function closeAsyncIterator(iterator: AsyncIterator<unknown>): Promise<void> {
  try {
    await iterator.return?.();
  } catch {
    // Cleanup errors must not replace the request or provider failure.
  }
}

function errorMessage(error: unknown, fallback: string): string {
  if (error instanceof Error && error.message.trim()) return error.message;
  if (typeof error === "string" && error.trim()) return error;
  return fallback;
}
