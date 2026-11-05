import {
  createRouter,
  RouterFrameworkError,
  type LeaseStore,
  type RouterModel,
  type RouterRequest,
  type RoutingPolicyDecision,
} from "@mupt-ai/dari-router";
import {
  FIXED_TURN_COST_COMPARISON_TURNS,
  LEASE_DECISION_TURN_LAG,
  isReasoningEffort,
  isRecord,
  type ReasoningEffort,
} from "@mupt-ai/dari-router/policy-engine";
import type { RequestRecord } from "@mupt-ai/dari-gateway/platform/platform";
import { selectorMessagesForInteraction } from "@mupt-ai/dari-gateway/strategies/selector_projection";

/**
 * Shadow evaluation of router selection on hosted traffic.
 *
 * Hosted requests are still served by the gateway's selection. After each
 * one, the router decides the same request from its own state (leases, pins,
 * speculation, prefetched leases) and the comparison is logged. The router's
 * policy replays the gateway selector's answer for that request, so shadow
 * evaluation calls no selector and a divergence isolates the decision
 * orchestration, not the selector.
 */
export type ShadowComparison = {
  router_id: string;
  request_id: string;
  conversation_id: string | null;
  agree: boolean;
  gateway: { model: string; reasoning_effort: ReasoningEffort; source: string | null };
  router:
    | { model: string; reasoning_effort: ReasoningEffort; source: string }
    | { error_code: string };
};

const EXPLICIT_MODEL_PREFIX = "dari/model/";
const PENDING_LEASE_TTL_MS = 30 * 60_000;

// Gateway decisions that ran (or adopted) a selector answer for this request.
const SELECTOR_SOURCES = new Set(["selector", "speculative_selector", "prefetched_lease"]);

const shadowExecutor = {
  execute(): never {
    throw new Error("Shadow routers select only.");
  },
};

export async function compareRouterSelection(
  record: RequestRecord,
  leaseStore: LeaseStore,
): Promise<ShadowComparison | null> {
  const { summary, row } = record;
  if (summary.selected_model === null || summary.selected_reasoning_effort === null) return null;
  const details = isRecord(row.decision_details) ? row.decision_details : {};
  const source = typeof details.decision_source === "string" ? details.decision_source : null;
  const models = routerModels(record);
  if (models.length === 0) return null;
  const conversationId = nonEmptyString(row.conversation_id);
  const turn = completedTurns(record);
  const answer = replayedAnswer(record, source, details, turn);
  const served = { model: summary.selected_model, reasoningEffort: summary.selected_reasoning_effort };
  // The gateway prefetches a lease's successor in the background, outside
  // any request record. At the turn it adopts that successor, give the
  // router the same prefetched answer, as its own prefetch would have.
  if (source === "prefetched_lease" && conversationId !== undefined && answer !== undefined) {
    await leaseStore.set(`pending:${conversationId}`, {
      model: answer.model,
      reasoningEffort: answer.reasoningEffort!,
      startTurn: turn,
      turnsRemaining: answer.leaseTurnsRemaining ?? 0,
      expiresAt: Date.now() + PENDING_LEASE_TTL_MS,
    });
  }
  const router = createRouter({
    models,
    executors: { shadow: shadowExecutor },
    policy: () => {
      if (answer === undefined) {
        throw new RouterFrameworkError(
          "policy",
          "The gateway made no selector decision for this request.",
          "shadow_no_replay",
        );
      }
      return answer;
    },
    // Harness background requests (titles, summaries) are served outside
    // conversation routing, as the gateway's auxiliary decision.
    auxiliary: () => (source === "auxiliary_request" ? served : undefined),
    leaseStore,
    strict: record.router.strict,
    speculative: record.router.speculativeRouting,
    leasePrefetchTurns: LEASE_DECISION_TURN_LAG,
    // The gateway's own pin key, present exactly when it pinned this request.
    sessionPinKey: () => record.sessionPinKey,
  });

  const base = {
    router_id: summary.router_id,
    request_id: summary.request_id,
    conversation_id: conversationId ?? null,
    gateway: { model: summary.selected_model, reasoning_effort: summary.selected_reasoning_effort, source },
  };
  try {
    const selection = await router.select(shadowRequest(record, conversationId, turn));
    return {
      ...base,
      agree:
        selection.decision.selectedModel === summary.selected_model &&
        selection.decision.reasoningEffort === summary.selected_reasoning_effort,
      router: {
        model: selection.decision.selectedModel,
        reasoning_effort: selection.decision.reasoningEffort,
        source: selection.source,
      },
    };
  } catch (error) {
    return {
      ...base,
      agree: false,
      router: { error_code: error instanceof RouterFrameworkError ? error.code : "router_error" },
    };
  }
}

// The conversation's position exactly as the gateway counts it: assistant
// messages in its selector projection of the history.
function completedTurns(record: RequestRecord): number {
  return selectorMessagesForInteraction(record.interaction).messages
    .filter((message) => message.role === "assistant")
    .length;
}

// The selector's answer as a router policy decision. A negotiated lease
// commits its turns including this one. A per-turn selector's pick is held
// until the gateway's next fixed-window boundary (every
// FIXED_TURN_COST_COMPARISON_TURNS completed turns), which the router keeps
// as a lease ending at the same conversation turn.
function replayedAnswer(
  record: RequestRecord,
  source: string | null,
  details: Record<string, unknown>,
  turn: number,
): RoutingPolicyDecision | undefined {
  if (source === null || !SELECTOR_SOURCES.has(source)) return undefined;
  const { summary } = record;
  const model = source === "speculative_selector" ? summary.next_model : summary.selected_model;
  const effort = source === "speculative_selector" ? summary.next_reasoning_effort : summary.selected_reasoning_effort;
  if (!model || !effort) return undefined;
  const leaseTurns = typeof details.selector_lease_turns === "number"
    ? details.selector_lease_turns
    : FIXED_TURN_COST_COMPARISON_TURNS - (turn % FIXED_TURN_COST_COMPARISON_TURNS);
  return {
    model,
    reasoningEffort: effort,
    ...(leaseTurns > 1 ? { leaseTurnsRemaining: leaseTurns - 1 } : {}),
  };
}

// The pairs the gateway could route this request to, grouped by model.
// Capabilities are all on: the gateway already decided eligibility,
// including capability, custom-rule, and cost pruning.
function routerModels(record: RequestRecord): RouterModel[] {
  const levelsByModel = new Map<string, ReasoningEffort[]>();
  for (const { model, reasoningEffort } of record.candidates) {
    if (!isReasoningEffort(reasoningEffort)) continue;
    const levels = levelsByModel.get(model) ?? [];
    if (!levels.includes(reasoningEffort)) levels.push(reasoningEffort);
    levelsByModel.set(model, levels);
  }
  return [...levelsByModel].map(([id, levels]) => {
    const defaultLevel = record.router.defaultThinkingLevels[id];
    return {
      id,
      executor: "shadow",
      reasoningEfforts: levels,
      ...(defaultLevel !== undefined && levels.includes(defaultLevel) ? { defaultReasoningEffort: defaultLevel } : {}),
      capabilities: { imageInput: true, toolUse: true, structuredOutput: true, streaming: true },
    };
  });
}

function shadowRequest(record: RequestRecord, conversationId: string | undefined, turn: number): RouterRequest {
  const requestedModel = record.interaction.model ?? "dari/routing";
  // The gateway honors a client's reasoning level only for a requested
  // dari/model/<id>, and only when that model supports it.
  const effort = record.interaction.reasoning?.effort;
  const explicitId = requestedModel.startsWith(EXPLICIT_MODEL_PREFIX)
    ? requestedModel.slice(EXPLICIT_MODEL_PREFIX.length)
    : null;
  const honorsEffort = explicitId !== null &&
    effort !== undefined &&
    (record.router.thinkingLevels[explicitId] ?? []).includes(effort);
  // Only the conversation's position matters to the router's selection here:
  // one placeholder exchange per completed turn.
  const items: RouterRequest["items"] = [];
  for (let index = 0; index < turn; index += 1) {
    items.push(
      { type: "message", role: "user", content: [{ type: "text", text: "" }] },
      { type: "message", role: "assistant", content: [{ type: "text", text: "" }] },
    );
  }
  items.push({ type: "message", role: "user", content: [{ type: "text", text: "" }] });
  return {
    protocol: "openai_chat_completions",
    requestedModel,
    items,
    tools: [],
    generation: {},
    stream: false,
    ...(conversationId === undefined ? {} : { cacheKey: conversationId }),
    ...(honorsEffort ? { reasoning: { effort: effort! } } : {}),
  };
}

function nonEmptyString(value: unknown): string | undefined {
  return typeof value === "string" && value.trim() ? value : undefined;
}
