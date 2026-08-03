// Reporting of served routing requests to the control plane. Most callers
// fire-and-forget; speculative completions await successful or failed ingest
// completion before returning so the immediate next turn can see next_model.
// Reporting failures are always logged and swallowed.

import {
  providerForModel,
  selectPrefixHit,
  type CandidateCostEstimate,
  type CandidatePruningAudit,
  type ChainHits,
  type ChatCompletionRequest,
  type PrefixHit,
  type PricingLookup,
  type ReasoningEffort,
  type RouterPrefixHit,
  type RoutingDecision,
  type RoutingStrategy,
} from "@dari/router-core";
import { HttpError, errorCode } from "../http/errors";
import {
  extendInteractionChain,
  extendInteractionLooseChain,
} from "../context/interaction_fingerprint";
import type { InteractionOutput, InteractionRequest, ProviderIdentity } from "../interaction/types";
import { captureRouterOutcome } from "../observability/posthog";
import { internalBackendFetch } from "../platform/internal_backend";
import type { ProviderStreamOutcome } from "../runtime/provider_stream_outcome";
import {
  selectorTraceFromError,
  type SelectorRun,
  type SelectorTrace,
} from "../strategies/routing";
import type { ResolvedRouter } from "../types";
import { trackBackgroundTelemetry } from "./background";
import { estimateBenchmarkReplay } from "./benchmark_replay";
import { toolResultObservations, toolSkillEvents } from "./tool_observations";

type ReportableProviderOutcome =
  | (Extract<ProviderStreamOutcome, { status: "completed" }> & {
      responseBody: Record<string, unknown>;
      providerLatencyMs: number;
    })
  | (Exclude<ProviderStreamOutcome, { status: "completed" }> & {
      providerLatencyMs: number;
    });

export type ProviderAttemptReport = {
  model: string;
  reasoning_effort: string;
  role: "primary" | "fallback";
  attempt: number;
  outcome: "completed" | "retryable_error" | "terminal_error";
};

export function scrubSecrets(text: string): string {
  // Include base64 chars so keys containing +/= are removed whole rather
  // than leaving a trailing fragment.
  return text.replace(/sk-[A-Za-z0-9+/_=-]{8,}/g, "sk-…");
}

// Cloud Logging caps entries at 256 KB and the Cloud Run agent splits longer
// stdout lines into fragments; one guard keeps pathological provider errors
// (request-payload echoes) from mangling log entries.
const LOG_TEXT_MAX_CHARS = 64 * 1024;

// Upper bound on how long a response's terminal marker waits for the
// prefix-state write. The write is one small intra-region round trip
// (tens of milliseconds typical); the cap only matters when the control
// plane is degraded, where closing the stream on time and letting the full
// report carry the entry is the right trade.
const PREFIX_STATE_WRITE_WAIT_MS = 1500;

function guardedLogText(text: string): string {
  const scrubbed = scrubSecrets(text);
  return scrubbed.length > LOG_TEXT_MAX_CHARS
    ? `${scrubbed.slice(0, LOG_TEXT_MAX_CHARS)}…[truncated]`
    : scrubbed;
}

function errorText(error: unknown): string | null {
  if (error instanceof Error && error.message) return error.message;
  return null;
}

export class RequestReporter {
  private selectorRun: SelectorRun | null = null;
  private selectorTrace: SelectorTrace | null = null;
  private adoptedSelectorOutput: {
    outputText: string | null;
    reason: string;
    candidates: readonly { model: string; reasoningEffort: string }[];
  } | null = null;
  private selectorOutputAccepted = false;
  private decision: RoutingDecision | null = null;
  private nextDecision: RoutingDecision | null = null;
  private fallbackDecision: RoutingDecision | null = null;
  private providerAttempts: ProviderAttemptReport[] = [];
  private decisionDetails: Record<string, unknown> = {};
  private reported = false;
  private prefixStatePromise: Promise<unknown> | null = null;
  private conversationTitlePromise: Promise<string | null> | null = null;

  constructor(
    private readonly args: {
      requestId: string;
      clientRequestId: string | null;
      credentials: ResolvedRouter;
      routerId: string;
      payload: ChatCompletionRequest;
      interaction: InteractionRequest;
      // This request's cache-breakpoint block position (non-system messages).
      blockDepth: number;
      zdr: boolean;
      strategy: RoutingStrategy;
      receivedAt: Date;
      startedMs: number;
      conversationId: string;
      // Depth of the identity hit that recovered conversationId; null when
      // this turn started a fresh conversation.
      identityMatchDepth: number | null;
      identityHit?: PrefixHit;
      hits: ChainHits;
      costEstimates: CandidateCostEstimate[];
      // Cache-aware selector-candidate pruning outcome. Null when custom
      // routing configuration cannot produce candidates.
      pruning: CandidatePruningAudit | null;
      pricing: PricingLookup | null;
      chainByModel: ReadonlyMap<string, string[]>;
      // The request's loose (client-durable) chain for the entry's loose
      // hash tier.
      looseChain: readonly string[];
      targetByModel: ReadonlyMap<string, ProviderIdentity>;
      fingerprints: { tool_choice_fp: string; response_format_fp: string };
    }
  ) {}

  attachSelectorRun(run: SelectorRun): void {
    this.selectorRun = run;
    this.selectorTrace = run;
    this.selectorOutputAccepted = true;
    this.decision = run.decision;
    this.nextDecision = run.decision;
    this.fallbackDecision = run.fallbackDecision ?? null;
  }

  attachSpeculativeSelectorRun(run: SelectorRun, servingDecision: RoutingDecision): void {
    this.selectorRun = run;
    this.selectorTrace = run;
    this.selectorOutputAccepted = true;
    this.decision = servingDecision;
    this.nextDecision = run.decision;
    this.fallbackDecision = run.fallbackDecision ?? null;
  }

  // Speculative execution can begin before a selector run; its serving
  // decision drives selected-model attribution, prefix entries, and errors.
  attachDecision(decision: RoutingDecision): void {
    this.decision = decision;
    this.nextDecision = decision;
  }

  attachFallbackDecision(decision: RoutingDecision | undefined): void {
    this.fallbackDecision = decision ?? null;
  }

  attachServingDecision(decision: RoutingDecision): void {
    this.decision = decision;
  }

  attachConversationTitle(title: Promise<string | null>): void {
    this.conversationTitlePromise ??= title;
  }

  recordProviderAttempt(attempt: ProviderAttemptReport): void {
    this.providerAttempts.push(attempt);
  }

  // Strategy-specific audit data (e.g. custom-rule drops and cache-aware
  // pruning) merged into the logged decision_details next to the strategy.
  attachAdoptedSelectorOutput(adopted: {
    outputText: string | null;
    reason: string;
    candidates: readonly { model: string; reasoningEffort: string }[];
  }): void {
    this.adoptedSelectorOutput = adopted;
  }

  attachDecisionDetails(details: Record<string, unknown>): void {
    this.decisionDetails = { ...this.decisionDetails, ...details };
  }

  // Resolves once this turn's prefix-state write has settled (committed,
  // failed, or timed out). Stream serializers hold the response's terminal
  // marker on this so the immediate next turn always resolves the entry;
  // the cap bounds the worst-case close delay, and the full report remains
  // the fallback writer whenever the fast write loses.
  waitForPrefixEntryWrite(): Promise<void> {
    const pending = this.prefixStatePromise;
    if (!pending) return Promise.resolve();
    return new Promise((resolve) => {
      const timer = setTimeout(() => resolve(), PREFIX_STATE_WRITE_WAIT_MS);
      void pending.then(
        () => {
          clearTimeout(timer);
          resolve();
        },
        () => {
          clearTimeout(timer);
          resolve();
        },
      );
    });
  }

  reportSelectorFailure(error: unknown): void {
    this.attachFailedSelectorTrace(error);
    const code = errorCode(error, "selector_execution_failed");
    this.send({ status: "selector_error", errorCode: code, errorMessage: errorText(error) ?? undefined });
  }

  // Catch-all for errors that escape the request handler after resolution
  // (missing provider key, thrown provider calls). send() is idempotent, so
  // paths that already reported are unaffected.
  reportFailure(error: unknown): void {
    this.attachFailedSelectorTrace(error);
    const code = errorCode(error, "internal_error");
    this.send({
      status: this.decision ? "provider_error" : "selector_error",
      errorCode: code,
      errorMessage: errorText(error) ?? undefined,
    });
  }

  private attachFailedSelectorTrace(error: unknown): void {
    const selectorTrace = selectorTraceFromError(error);
    if (!selectorTrace) return;
    this.selectorTrace = selectorTrace;
    this.selectorOutputAccepted = false;
  }

  // Stream serializers and the non-stream runtime classify the terminal
  // outcome before reporting. This method persists that exact classification
  // instead of re-inferring it from nullable messages and error flags.
  reportProviderOutcome(args: ReportableProviderOutcome): void {
    if (args.status === "aborted") {
      this.send({
        status: "aborted",
        errorCode: "client_disconnected",
        providerLatencyMs: args.providerLatencyMs,
      });
      return;
    }
    if (args.status === "provider_error") {
      this.send({
        status: "provider_error",
        errorCode: "provider_execution_failed",
        errorMessage:
          typeof args.message.errorMessage === "string" ? args.message.errorMessage : undefined,
        providerMessage: args.message,
        providerLatencyMs: args.providerLatencyMs,
      });
      return;
    }
    this.send({
      status: "completed",
      providerMessage: args.message,
      interactionOutput: args.output,
      responseBody: args.responseBody,
      providerLatencyMs: args.providerLatencyMs,
    });
  }

  private pricingKnown(model: string): boolean {
    try {
      return this.args.pricing?.(model) != null;
    } catch {
      return false;
    }
  }

  private send(outcome: {
    status: "completed" | "provider_error" | "selector_error" | "aborted";
    errorCode?: string;
    errorMessage?: string;
    providerMessage?: Record<string, unknown>;
    interactionOutput?: InteractionOutput;
    responseBody?: Record<string, unknown>;
    providerLatencyMs?: number;
  }): void {
    if (this.reported) return;
    this.reported = true;
    try {
      const a = this.args;
      const scrubbedError = outcome.errorMessage ? guardedLogText(outcome.errorMessage) : null;
      if (outcome.status !== "completed" && outcome.status !== "aborted") {
        // Provider errors can echo request content; logs are outside the
        // ingest boundary's ZDR scrub, so only the code is logged.
        console.error(
          "routing request failed",
          JSON.stringify({
            request_id: a.requestId,
            router_id: a.routerId,
            status: outcome.status,
            error_code: outcome.errorCode ?? null,
          })
        );
      }
      const run = this.selectorRun;
      const selectorTrace = this.selectorTrace;
      const decision = this.decision;
      const selectedModel = decision?.selectedModel ?? null;
      const reasoningBucket = decision?.reasoningEffort ?? null;
      // A completed fallback attempt means the intended pair failed this
      // turn: the next-turn recommendation and any lease countdown follow the
      // pair that actually served instead of re-pinning the failed one.
      const fallbackServed = this.providerAttempts.some(
        (attempt) => attempt.role === "fallback" && attempt.outcome === "completed",
      );
      const nextModel = fallbackServed
        ? selectedModel
        : this.nextDecision?.selectedModel ?? selectedModel;
      const nextReasoningEffort = fallbackServed
        ? reasoningBucket
        : this.nextDecision?.reasoningEffort ?? reasoningBucket;
      const selectedProvider = selectedModel ? providerForModel(selectedModel) : null;
      const keySource = selectedModel && selectedProvider
        ? (a.credentials.provider_key_sources?.[selectedProvider] ?? "user")
        : null;
      const selectedEstimate = a.costEstimates.find(
        (item) =>
          item.model === selectedModel &&
          item.reasoning_effort === reasoningBucket,
      );
      const usage = isRecord(outcome.providerMessage?.usage) ? outcome.providerMessage.usage : null;
      const pricingKnown = selectedModel ? this.pricingKnown(selectedModel) : null;
      const requestKindValue = requestKind(a.interaction);
      const inputTokens = tokenCount(usage?.input) ?? 0;
      const cacheReadTokens = tokenCount(usage?.cacheRead) ?? 0;
      const cacheWriteTokens = tokenCount(usage?.cacheWrite) ?? 0;
      const outputTokens = tokenCount(usage?.output) ?? 0;
      const benchmarkReplay = estimateBenchmarkReplay({
        enabledModels: a.credentials.enabled_models,
        modelPrices: a.credentials.model_prices ?? {},
        priorHit: a.identityHit,
        receivedAtMs: a.receivedAt.getTime(),
        promptTokens: inputTokens + cacheReadTokens + cacheWriteTokens,
        outputTokens,
      });
      const selectedChain = selectedModel ? a.chainByModel.get(selectedModel) : undefined;
      const selectedTarget = selectedModel ? a.targetByModel.get(selectedModel) : undefined;
      const completedPrefix =
        outcome.status === "completed" &&
        outcome.interactionOutput &&
        selectedModel &&
        selectedChain &&
        selectedTarget
          ? buildCompletedPrefixHit({
              request: a.interaction,
              output: outcome.interactionOutput,
              model: selectedModel,
              nextModel,
              nextReasoningEffort,
              reasoningBucket,
              // The strategy stamps remaining = turns - 1 assuming the
              // granting turn served the leased pair. A speculative switch
              // serves the previous pair instead, so the commitment has not
              // started: credit the turn back.
              leaseTurnsRemaining: leaseCountdownForPrefix({
                served: decision ?? null,
                next: this.nextDecision,
                fallbackServed,
              }),
              reason: this.nextDecision?.reason ?? decision?.reason ?? null,
              chain: selectedChain,
              looseChain: a.looseChain,
              target: selectedTarget,
              conversationId: a.conversationId,
              blockDepth: a.blockDepth,
              fingerprints: a.fingerprints,
              usage,
              benchmarkReplayDepth: benchmarkReplay.depth,
            })
          : null;
      const prefixEntry = completedPrefix === null
        ? null
        : prefixEntryForIngest(completedPrefix);

      // Touch the SELECTED model's hit whose provider cache was just read (on
      // a switch-back it is shallower than the global deepest hit), so its
      // freshness clock restarts. For effort-keyed models that is the entry
      // in the serving reasoning bucket; a cross-effort turn read no existing
      // entry, and refreshing another bucket's entry would keep a partition
      // alive that the provider never touched.
      const touchedHash =
        outcome.status === "completed" && selectedModel && cacheReadTokens > 0
          ? (selectPrefixHit(a.hits, selectedModel, reasoningBucket ?? "off")?.entry.hash ?? null)
          : null;

      // Fast-path prefix-state write, committed before the response's
      // terminal marker is released (waitForPrefixEntryWrite): the next
      // turn — even one arriving milliseconds after stream close — always
      // resolves this turn's conversation id and next-model prediction.
      // The full report below re-applies the same state idempotently, so a
      // lost or timed-out fast write only degrades to the old ordering.
      // A completed fallback breaks any lease commitment, prefetched ones
      // included: without this clear, a stale stamp could outlive the broken
      // lease and be adopted after a later lease whose own prefetch failed.
      // The depth fence orders it safely against in-flight prefetch writes.
      if (fallbackServed) {
        trackBackgroundTelemetry(
          reportPendingLease({
            routerId: a.routerId,
            conversationId: a.conversationId,
            decidedAtDepth: a.blockDepth,
            lease: null,
          }),
        );
      }
      if (prefixEntry !== null || touchedHash !== null) {
        this.prefixStatePromise = reportPrefixState({
          organization_id: a.credentials.organization_id,
          router_id: a.routerId,
          received_at: a.receivedAt.toISOString(),
          zdr: a.zdr,
          prefix_entry: prefixEntry,
          touched_prefix_hash: touchedHash,
        });
        trackBackgroundTelemetry(this.prefixStatePromise);
      }

      const ingestPayload = {
        request_id: this.args.requestId,
        client_request_id: a.clientRequestId,
        organization_id: a.credentials.organization_id,
        router_id: a.routerId,
        api_key_id: a.credentials.api_key_id,
        attributed_user_id: a.credentials.attributed_user_id,
        source_protocol: a.interaction.sourceProtocol,
        request_kind: requestKindValue,
        received_at: a.receivedAt.toISOString(),
        completed_at: new Date().toISOString(),
        stream: a.payload.stream === true,
        zdr: a.zdr,
        status: outcome.status,
        error_code: outcome.errorCode ?? null,
        error_message: scrubbedError,
        conversation_id: a.conversationId,
        prefix_match_depth: a.identityMatchDepth ?? a.hits.deepest?.depth ?? null,
        prefix_warm_tokens: selectedEstimate?.warm_tokens ?? null,
        message_count: a.payload.messages?.length ?? 0,
        has_tools: Boolean(a.payload.tools?.length),
        request_metadata: safeRequestMetadata(a.payload),
        selected_model: selectedModel,
        selected_provider: selectedProvider,
        provider_key_source: keySource,
        selector_latency_ms: selectorTrace?.latencyMs ?? null,
        provider_latency_ms: outcome.providerLatencyMs ?? null,
        total_latency_ms: Date.now() - a.startedMs,
        client_request_json: JSON.stringify(a.payload),
        client_response_json:
          outcome.responseBody ? JSON.stringify(outcome.responseBody) : null,
        selector: selectorTrace
          ? selectorIngest({
              trace: selectorTrace,
              reason: run?.decision.reason ?? null,
              outputAccepted: this.selectorOutputAccepted,
              pricingKnown: this.pricingKnown(selectorTrace.selectorModel),
            })
          : this.adoptedSelectorOutput
            ? {
                selector_model: "grpo-policy",
                candidate_models: this.adoptedSelectorOutput.candidates.map(
                  (candidate) => ({
                    model: candidate.model,
                    thinking_level: candidate.reasoningEffort,
                  }),
                ),
                reason: this.adoptedSelectorOutput.reason,
                output_text: this.adoptedSelectorOutput.outputText,
              }
            : null,
        decision_details: {
          strategy: a.strategy,
          selected_reasoning_effort: reasoningBucket,
          next_reasoning_effort: nextReasoningEffort,
          ...(this.fallbackDecision
            ? {
                fallback_model: this.fallbackDecision.selectedModel,
                fallback_reasoning_effort:
                  this.fallbackDecision.reasoningEffort,
              }
            : {}),
          ...(this.providerAttempts.length > 0
            ? { provider_attempts: this.providerAttempts }
            : {}),
          ...this.decisionDetails,
          ...(a.pruning ? { candidate_pruning: a.pruning } : {}),
        },
        // Model/provider/key source and latency live at the top level (they
        // apply to failures with no provider call too).
        provider_call:
          selectedModel && selectedProvider && outcome.providerMessage
            ? {
                stop_reason:
                  typeof outcome.providerMessage.stopReason === "string"
                    ? outcome.providerMessage.stopReason
                    : null,
                usage: usageIngest(usage, pricingKnown === true),
              }
            : null,
        benchmark_replay_cost_usd:
          usage === null ? null : costString(benchmarkReplay.costUsd),
        tool_skill_events: toolSkillEvents({
          routerId: a.routerId,
          request: a.interaction,
          output: outcome.interactionOutput,
          zdr: a.zdr,
        }),
        tool_result_observations: toolResultObservations({
          routerId: a.routerId,
          request: a.interaction,
          zdr: a.zdr,
        }),
        prefix_entry: prefixEntry,
        touched_prefix_hash: touchedHash,
      };

      captureRouterOutcome({
        distinctId:
          a.credentials.attributed_user_id ??
          a.credentials.api_key_id ??
          a.credentials.organization_id,
        properties: {
          request_id: a.requestId,
          organization_id: a.credentials.organization_id,
          router_id: a.routerId,
          api_key_id: a.credentials.api_key_id,
          source_protocol: a.interaction.sourceProtocol,
          request_kind: requestKindValue,
          status: outcome.status,
          error_code: outcome.errorCode ?? null,
          stream: a.payload.stream === true,
          zdr: a.zdr,
          strategy: a.strategy,
          selected_model: selectedModel,
          selected_provider: selectedProvider,
          selected_reasoning_effort: reasoningBucket,
          next_model: nextModel,
          next_reasoning_effort: nextReasoningEffort,
          fallback_model: this.fallbackDecision?.selectedModel ?? null,
          fallback_reasoning_effort:
            this.fallbackDecision?.reasoningEffort ?? null,
          provider_key_source: keySource,
          message_count: a.payload.messages?.length ?? 0,
          tool_count: a.payload.tools?.length ?? 0,
          candidate_count: a.costEstimates.length,
          provider_attempt_count: this.providerAttempts.length,
          prefix_match_depth: a.identityMatchDepth ?? a.hits.deepest?.depth ?? null,
          prefix_warm_tokens: selectedEstimate?.warm_tokens ?? null,
          selector_latency_ms: selectorTrace?.latencyMs ?? null,
          provider_latency_ms: outcome.providerLatencyMs ?? null,
          total_latency_ms: Date.now() - a.startedMs,
          input_tokens: tokenCount(usage?.input),
          cache_read_tokens: tokenCount(usage?.cacheRead),
          cache_write_tokens: tokenCount(usage?.cacheWrite),
          output_tokens: tokenCount(usage?.output),
          total_tokens: tokenCount(usage?.totalTokens),
          total_cost_usd:
            pricingKnown === true && isRecord(usage?.cost)
              ? finiteNumber(usage.cost.total)
              : null,
          pricing_known: pricingKnown,
        },
      });
      const requestReport = reportRoutingRequest(ingestPayload);
      trackBackgroundTelemetry(requestReport);
      if (this.conversationTitlePromise) {
        trackBackgroundTelemetry(
          Promise.all([requestReport, this.conversationTitlePromise])
            .then(([requestRecordId, title]) =>
              requestRecordId && title
                ? reportConversationTitle(requestRecordId, title)
                : undefined,
            )
            .catch(() => {
              console.error("conversation title report failed");
            }),
        );
      }
    } catch (error) {
      console.error("routing report assembly failed", error);
    }
  }
}

export type CompletedPrefixHit = Omit<RouterPrefixHit, "updated_at">;

export function buildCompletedPrefixHit(args: {
  request: InteractionRequest;
  output: InteractionOutput;
  model: string;
  nextModel: string | null;
  nextReasoningEffort: ReasoningEffort | null;
  reasoningBucket: ReasoningEffort | null;
  // Countdown persisted by lease-aware routing; null when deciding per turn.
  leaseTurnsRemaining: number | null;
  reason: string | null;
  chain: string[];
  looseChain: readonly string[];
  target: ProviderIdentity;
  conversationId: string;
  blockDepth: number;
  fingerprints: { tool_choice_fp: string; response_format_fp: string };
  usage: Record<string, unknown> | null;
  benchmarkReplayDepth: number;
}): CompletedPrefixHit | null {
  if (args.chain.length === 0) return null;
  const outputExtension = extendOutputPrefix({
    request: args.request,
    output: args.output,
    chain: args.chain,
    target: args.target,
  });
  const hash = outputExtension.at(-1);
  if (hash === undefined) return null;
  const inputTokens = tokenCount(args.usage?.input) ?? 0;
  const cacheReadTokens = tokenCount(args.usage?.cacheRead) ?? 0;
  const cacheWriteTokens = tokenCount(args.usage?.cacheWrite) ?? 0;
  return {
    hash,
    loose_hash: looseOutputHash(args.looseChain, args.output, args.request.sourceProtocol),
    conversation_id: args.conversationId,
    model: args.model,
    next_model: args.nextModel,
    next_reasoning_effort: args.nextReasoningEffort,
    message_depth: args.chain.length + outputExtension.length,
    block_depth: args.blockDepth,
    input_tokens: inputTokens,
    cache_read_tokens: cacheReadTokens,
    cache_write_tokens: cacheWriteTokens,
    prompt_tokens: inputTokens + cacheReadTokens + cacheWriteTokens,
    benchmark_replay_depth: args.benchmarkReplayDepth,
    tool_choice_fp: args.fingerprints.tool_choice_fp,
    response_format_fp: args.fingerprints.response_format_fp,
    reasoning_bucket: args.reasoningBucket,
    lease_turns_remaining: args.leaseTurnsRemaining,
    reason: args.reason,
  };
}

export function leaseCountdownForPrefix(args: {
  served: RoutingDecision | null;
  next: RoutingDecision | null;
  // True when a completed fallback attempt served this turn: the granted
  // pair failed, so no countdown survives regardless of who granted it.
  fallbackServed?: boolean;
}): number | null {
  if (args.fallbackServed === true) return null;
  const granted = args.next ?? args.served;
  const remaining = granted?.leaseTurnsRemaining;
  if (remaining === undefined || remaining === null) return null;
  const servedGrantedPair =
    args.next === null ||
    (args.served !== null &&
      args.served.selectedModel === args.next.selectedModel &&
      args.served.reasoningEffort === args.next.reasoningEffort);
  return servedGrantedPair ? remaining : remaining + 1;
}

export async function reportPendingLease(args: {
  routerId: string;
  conversationId: string;
  // Conversation depth this write was decided at; the control plane fences
  // out writes decided shallower than the last applied one.
  decidedAtDepth: number;
  lease: {
    model: string;
    reasoningEffort: string;
    turns: number;
    reason: string;
    outputText: string | null;
  } | null;
}): Promise<void> {
  try {
    const response = await internalBackendFetch("/internal/routing/prefix-entries/pending-lease", {
      router_id: args.routerId,
      conversation_id: args.conversationId,
      decided_at_depth: args.decidedAtDepth,
      pending_lease: args.lease === null
        ? null
        : {
            model: args.lease.model,
            reasoning_effort: args.lease.reasoningEffort,
            turns: args.lease.turns,
            reason: args.lease.reason,
            output_text: args.lease.outputText,
          },
    });
    if (!response.ok) {
      console.error(`pending-lease ingest failed with status ${response.status}`);
    }
  } catch (error) {
    console.error("pending-lease ingest failed", error);
  }
}

function prefixEntryForIngest(hit: CompletedPrefixHit): Record<string, unknown> {
  const { hash, loose_hash, ...entry } = hit;
  return { prefix_hash: hash, loose_prefix_hash: loose_hash ?? null, ...entry };
}

// Loose-tier hash for the entry: the request's loose chain extended with the
// reply. Best-effort — a null loose hash only forfeits echo-mutation
// tolerance for this one turn, never the entry itself.
function looseOutputHash(
  looseChain: readonly string[],
  output: InteractionOutput,
  sourceProtocol: InteractionRequest["sourceProtocol"],
): string | null {
  const lastHash = looseChain[looseChain.length - 1];
  if (lastHash === undefined) return null;
  try {
    return extendInteractionLooseChain(lastHash, output, sourceProtocol).at(-1) ?? null;
  } catch (error) {
    console.error("loose prefix extension failed", error);
    return null;
  }
}

function requestKind(interaction: InteractionRequest): "user_message" | "tool_continuation" | "other" {
  for (let index = interaction.items.length - 1; index >= 0; index -= 1) {
    const item = interaction.items[index];
    if (item.type === "tool_result") return "tool_continuation";
    if (item.type === "message") {
      if (item.role === "system" || item.role === "developer") continue;
      return item.role === "user" ? "user_message" : "other";
    }
  }
  return "other";
}

function extendOutputPrefix(args: {
  request: InteractionRequest;
  output: InteractionOutput;
  chain: string[];
  target: ProviderIdentity;
}): string[] {
  const lastHash = args.chain[args.chain.length - 1];
  return extendInteractionChain(lastHash, args.output, args.target, {
    includeItemIds: carriesItemIds(args.request),
    sourceProtocol: args.request.sourceProtocol,
  });
}

// Codex strips provider-returned item ids from stateless HTTP requests unless
// its ItemIds feature is active. Existing input ids are the only request-side
// evidence that newly returned ids will be carried into the next turn.
function carriesItemIds(request: InteractionRequest): boolean {
  return request.items.some((item) => "id" in item && typeof item.id === "string" && item.id.length > 0);
}

// Content-free request shape: roles, counts, and option values, never
// message or tool content. Safe to persist even for ZDR routers, where it is
// the only request context retained.
function safeRequestMetadata(payload: ChatCompletionRequest): Record<string, unknown> {
  const messages = payload.messages ?? [];
  const options: Record<string, unknown> = {};
  if (typeof payload.temperature === "number") options.temperature = payload.temperature;
  if (typeof payload.top_p === "number") options.top_p = payload.top_p;
  if (typeof payload.max_tokens === "number") options.max_tokens = payload.max_tokens;
  if (typeof payload.max_completion_tokens === "number") options.max_completion_tokens = payload.max_completion_tokens;
  if (payload.response_format?.type) options.response_format = payload.response_format.type;
  if (payload.tool_choice !== undefined) {
    options.tool_choice = typeof payload.tool_choice === "string" ? payload.tool_choice : "function";
  }
  return {
    stream: payload.stream === true,
    message_roles: messages.map((message) => (typeof message.role === "string" ? message.role : "unknown")),
    tool_count: payload.tools?.length ?? 0,
    options,
  };
}

function selectorIngest(args: {
  trace: SelectorTrace;
  reason: string | null;
  outputAccepted: boolean;
  pricingKnown: boolean;
}): Record<string, unknown> {
  const { trace } = args;
  return {
    selector_model: trace.selectorModel,
    candidate_models: trace.selectorInput.candidate_pairs.map((candidate) => ({
      model: candidate.model,
      thinking_level: candidate.thinking_level,
    })),
    evals: trace.selectorInput.imported_evals.flatMap((card) => {
      const id = card.id;
      const name = card.name;
      return typeof id === "string" && typeof name === "string" ? [{ id, name }] : [];
    }),
    cost_estimates: trace.selectorInput.cost_estimates,
    previous_model: trace.selectorInput.previous_decision?.model ?? null,
    reason: args.reason,
    prompt_json: JSON.stringify(trace.selectorRequest),
    output_text: selectorOutputText(trace, args.outputAccepted),
    usage: usageIngest(trace.usage, args.pricingKnown),
  };
}

function selectorOutputText(trace: SelectorTrace, accepted: boolean): string {
  const rejected = trace.rejectedOutputTexts ?? [];
  if (rejected.length === 0) return trace.outputText;
  return JSON.stringify({
    schema_version: 1,
    kind: "selector_output_attempts",
    attempts: [
      ...rejected.map((outputText) => ({
        outcome: "rejected",
        output_text: outputText,
      })),
      {
        outcome: accepted ? "accepted" : "rejected",
        output_text: trace.outputText,
      },
    ],
  });
}

// Matches the backend's ROUTING_INGEST_MAX_BYTES. Reports that would exceed
// it shed content fields (largest first) instead of losing the whole row:
// the request blob is the dominant term (provider request caps bound it, but
// those caps are not ours to control), then the response and selector texts.
// Metadata, usage, costs, and the prefix entry always survive. Under ZDR the
// content fields are already null, so shedding never applies.
const INGEST_MAX_BYTES = 64 * 1024 * 1024;

export function boundedIngestBody(
  payload: Record<string, unknown>,
  maxBytes: number = INGEST_MAX_BYTES
): string {
  let body = JSON.stringify(payload);
  if (Buffer.byteLength(body, "utf8") <= maxBytes) return body;
  console.error(
    "routing report exceeds ingest cap; dropping client_request_json",
    JSON.stringify({ request_id: payload.request_id ?? null })
  );
  payload = { ...payload, client_request_json: null };
  body = JSON.stringify(payload);
  if (Buffer.byteLength(body, "utf8") <= maxBytes) return body;
  console.error(
    "routing report still exceeds ingest cap; dropping response and selector texts",
    JSON.stringify({ request_id: payload.request_id ?? null })
  );
  const selector = isRecord(payload.selector)
    ? { ...payload.selector, prompt_json: null, output_text: null }
    : payload.selector;
  return JSON.stringify({ ...payload, client_response_json: null, selector });
}

function reportRoutingRequest(payload: Record<string, unknown>): Promise<string | null> {
  return internalBackendFetch("/internal/routing/requests", boundedIngestBody(payload))
    .then(async (response) => {
      if (!response.ok) {
        console.error(`routing log ingest failed with status ${response.status}`);
        return null;
      }
      const body: unknown = await response.json().catch(() => null);
      return isRecord(body) && typeof body.id === "string" ? body.id : null;
    })
    .catch((error) => {
      console.error("routing log ingest failed", error);
      return null;
    });
}

function reportPrefixState(payload: Record<string, unknown>): Promise<void> {
  return internalBackendFetch("/internal/routing/prefix-entries", payload)
    .then((response) => {
      if (!response.ok) {
        console.error(`routing prefix-state ingest failed with status ${response.status}`);
      }
    })
    .catch((error) => {
      console.error("routing prefix-state ingest failed", error);
    });
}

function reportConversationTitle(requestRecordId: string, title: string): Promise<void> {
  return internalBackendFetch(
    `/internal/routing/requests/${encodeURIComponent(requestRecordId)}/conversation-title`,
    { title },
  )
    .then((response) => {
      if (!response.ok) {
        console.error(`conversation title ingest failed with status ${response.status}`);
      }
    })
    .catch(() => {
      console.error("conversation title ingest failed");
    });
}

// pi-ai usage -> RoutingUsageIngest. Costs ride along as strings so the
// backend's Decimal columns parse them exactly; pricing_known=false marks
// catalog-missing models whose pi-ai cost would otherwise read as $0.
function usageIngest(
  usage: Record<string, unknown> | null,
  pricingKnown: boolean
): Record<string, unknown> | null {
  if (!usage) return null;
  const cost = isRecord(usage.cost) ? usage.cost : {};
  return {
    input_tokens: tokenCount(usage.input),
    cache_read_tokens: tokenCount(usage.cacheRead),
    cache_write_tokens: tokenCount(usage.cacheWrite),
    output_tokens: tokenCount(usage.output),
    total_tokens: tokenCount(usage.totalTokens),
    input_cost_usd: pricingKnown ? costString(cost.input) : null,
    cache_read_cost_usd: pricingKnown ? costString(cost.cacheRead) : null,
    cache_write_cost_usd: pricingKnown ? costString(cost.cacheWrite) : null,
    output_cost_usd: pricingKnown ? costString(cost.output) : null,
    total_cost_usd: pricingKnown ? costString(cost.total) : null,
    pricing_known: pricingKnown,
  };
}

function tokenCount(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? Math.trunc(value) : null;
}

function finiteNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function costString(value: unknown): string | null {
  return typeof value === "number" && Number.isFinite(value) ? String(value) : null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
