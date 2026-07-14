import type { Message } from "@earendil-works/pi-ai";
import type { ModelRef } from "../types.js";
import { DEFAULT_SANDBOX_THINKING_LEVEL } from "../agent/defaults.js";
import { canonicalModelRef } from "../models/modelRegistry.js";
import { shuffled, type Rng } from "../utils/random.js";
import {
  evalsSection,
  jitteredRowEvals,
  sampleMetricCount,
  sampleMetricSubset,
  type EvalMetric,
  type MetricsPerRowRange,
} from "./router_evals.js";

// Assembles router SFT rows from a baseline/fork run's per-task
// result/decisions.jsonl plus the raw turn context artifacts the decision
// rows point at (result/contexts/baseline/turn-NNN.json.gz).
// --models is ordered worst->best, the
// label is the weakest passing config among the models offered in the row,
// and each fork is exported once with the full selected model list plus
// seeded random subset variants.

export interface RouterDatasetContext {
  systemPrompt: string;
  availableTools: Array<{ name: string; description?: string }>;
}

// One row of a baseline/fork run's result/decisions.jsonl (kind
// "router_decision", written by src/agent/decisions.ts).
export interface RouterDatasetDecision {
  decisionId: string;
  taskId: string;
  turn: number;
  contextPath: string;
  candidates: Array<{ model: ModelRef; pathId: string }>;
  label: {
    labelStatus: string;
    passingModels?: ModelRef[];
    failingModels?: ModelRef[];
    preferredModel?: ModelRef;
  };
}

export interface SftChatRow {
  messages: [
    { role: "system"; content: string },
    { role: "user"; content: string },
    { role: "assistant"; content: string },
  ];
  meta: {
    decisionId: string;
    taskId: string;
    turn: number;
    offeredModels: string[];
    label: string;
    variant: "full" | "subset";
    evalMetrics: string[];
  };
}

export function modelConfigId(ref: ModelRef): string {
  // Missing thinkingLevel means the sandbox default, matching sameModel in
  // src/agent/modelIdentity.ts.
  return `${ref.provider}/${ref.model}:${ref.thinkingLevel ?? DEFAULT_SANDBOX_THINKING_LEVEL}`;
}

export function parseModelConfigId(id: string): ModelRef {
  const slash = id.indexOf("/");
  const colon = id.lastIndexOf(":");
  if (slash <= 0 || colon <= slash + 1 || colon === id.length - 1) {
    throw new Error(`Invalid model config id "${id}"; expected provider/model:thinkingLevel`);
  }
  return {
    provider: id.slice(0, slash),
    model: id.slice(slash + 1, colon),
    thinkingLevel: id.slice(colon + 1) as NonNullable<ModelRef["thinkingLevel"]>,
  };
}

// Identity key for matching only: resolves provider aliases (e.g. Fireworks
// shorthand vs accounts/fireworks/models/... ids) like sameModel does, so a
// run's stored spelling matches whatever spelling --models uses. Prompts and
// labels keep the --models spelling.
export function modelMatchKey(ref: ModelRef): string {
  return modelConfigId(canonicalModelRef(ref));
}

export function modelMatchKeyOfId(id: string): string {
  return modelMatchKey(parseModelConfigId(id));
}

export function assertDistinctModelConfigs(ids: readonly string[]): void {
  const keyToId = new Map<string, string>();
  for (const id of ids) {
    const key = modelMatchKeyOfId(id);
    const existing = keyToId.get(key);
    if (existing !== undefined) {
      throw new Error(`--models entries "${existing}" and "${id}" are the same model config`);
    }
    keyToId.set(key, id);
  }
}

export function weakestPassingLabel(offeredWorstFirst: readonly string[], passing: ReadonlySet<string>): string | undefined {
  return offeredWorstFirst.find((id) => passing.has(id));
}

export interface OfferedVariant {
  offeredModels: string[];
  variant: "full" | "subset";
}

export function sampleOfferedVariants(options: {
  selectedWorstFirst: readonly string[];
  passing: ReadonlySet<string>;
  subsetsPerFork: number;
  rng: () => number;
}): OfferedVariant[] {
  const { selectedWorstFirst, passing, subsetsPerFork, rng } = options;
  if (!selectedWorstFirst.some((id) => passing.has(id))) return [];

  const variants: OfferedVariant[] = [{ offeredModels: [...selectedWorstFirst], variant: "full" }];
  const seen = new Set([selectedWorstFirst.join("|")]);
  // Independent 1/2 inclusion draws uniformly over all subsets; rejecting
  // invalid/seen draws keeps the distribution uniform over the remaining
  // valid subsets.
  const maxAttemptsPerSubset = 20;
  for (let produced = 0; produced < subsetsPerFork; produced += 1) {
    let subset: string[] | undefined;
    for (let attempt = 0; attempt < maxAttemptsPerSubset; attempt += 1) {
      const sampled = selectedWorstFirst.filter(() => rng() < 0.5);
      if (sampled.length < 2) continue;
      if (!sampled.some((id) => passing.has(id))) continue;
      const key = sampled.join("|");
      if (seen.has(key)) continue;
      seen.add(key);
      subset = sampled;
      break;
    }
    if (!subset) break;
    variants.push({ offeredModels: subset, variant: "subset" });
  }
  return variants;
}

export interface TranscriptRenderOptions {
  maxTranscriptChars: number;
}

// Messages are rendered whole — the router sees exactly what the agent saw
// (thinking blocks excepted). When the transcript exceeds the budget, whole
// messages are dropped oldest-first: the prompt scaffold (benchmarks, model
// menu, agent system prompt, tools) always survives, and routing leans on
// the most recent activity.
export function renderTranscript(messages: readonly Message[], options: TranscriptRenderOptions): string {
  const segments = messages.flatMap((message) => renderMessage(message));
  return truncateSegments(segments, options.maxTranscriptChars);
}

// Policy training audits token lengths after applying the real tokenizer, so
// it must not discard old messages using a character heuristic first.
export function renderTranscriptFully(messages: readonly Message[]): string {
  return messages.flatMap((message) => renderMessage(message)).join("\n\n");
}

function renderMessage(message: Message): string[] {
  if (message.role === "user") {
    return [`[user]\n${textOf(message.content)}`];
  }
  if (message.role === "assistant") {
    const parts: string[] = [];
    for (const block of message.content) {
      // Thinking blocks are the baseline model's private reasoning; the
      // router must judge from the visible conversation alone.
      if (block.type === "thinking") continue;
      if (block.type === "text" && block.text) parts.push(`[assistant]\n${block.text}`);
      if (block.type === "toolCall") {
        parts.push(`[assistant tool call] ${block.name}(${JSON.stringify(block.arguments ?? {})})`);
      }
    }
    return parts;
  }
  const header = message.isError ? "tool error" : "tool result";
  return [`[${header}: ${message.toolName}]\n${textOf(message.content)}`];
}

function textOf(content: string | ReadonlyArray<{ type: string; text?: string }>): string {
  if (typeof content === "string") return content;
  return content
    .filter((block) => block.type === "text" && typeof block.text === "string")
    .map((block) => block.text)
    .join("\n");
}

// Keep as many trailing segments as fit, dropping from the beginning.
// Output never exceeds maxChars.
export function truncateSegments(segments: readonly string[], maxChars: number): string {
  const full = segments.join("\n\n");
  if (full.length <= maxChars) return full;

  const markerReserve = `[... ${segments.length} earlier messages dropped ...]`.length + 2;
  const tail: string[] = [];
  let used = markerReserve;
  for (let index = segments.length - 1; index >= 0; index -= 1) {
    const segment = segments[index] ?? "";
    const cost = segment.length + 2;
    if (used + cost > maxChars) break;
    tail.unshift(segment);
    used += cost;
  }
  // A single over-budget segment (one huge tool result) keeps its own tail —
  // the most recent output — rather than yielding an empty transcript.
  if (tail.length === 0) {
    const newest = segments[segments.length - 1] ?? "";
    const marker = `[... earlier messages and the start of this one dropped ...]\n`;
    return marker + newest.slice(Math.max(0, newest.length - (maxChars - marker.length)));
  }
  const marker = `[... ${segments.length - tail.length} earlier messages dropped ...]`;
  return [marker, ...tail].join("\n\n");
}

export const ROUTER_SYSTEM_PROMPT = [
  "You are a model router for a coding agent.",
  "You are shown the agent's conversation so far and a list of available models with benchmark scores, ordered weakest to strongest.",
  "Pick the weakest model that can still complete the task successfully from this point.",
  'Respond with JSON only, exactly: {"provider":"...","model":"...","thinkingLevel":"..."}',
].join(" ");

export function buildUserPrompt(options: {
  offeredModels: readonly string[];
  evals: Readonly<Record<string, Record<string, number>>>;
  evalsSection: string;
  context: RouterDatasetContext;
  transcript: string;
}): string {
  const modelLines = options.offeredModels.map((id) => {
    const scores = options.evals[id] ?? {};
    const parts = Object.entries(scores).map(([key, value]) => `${key}: ${value}`);
    return `- ${id} (${parts.join(", ")})`;
  });
  const toolNames = options.context.availableTools.map((tool) => tool.name).join(", ");
  return [
    options.evalsSection,
    "Available models (weakest to strongest):",
    ...modelLines,
    "",
    "Agent system prompt:",
    options.context.systemPrompt,
    "",
    `Agent tools: ${toolNames}`,
    "",
    "Conversation so far:",
    options.transcript,
    "",
    "Which is the weakest model that will still succeed from here?",
  ].join("\n");
}

export function buildRowsForDecision(options: {
  decision: RouterDatasetDecision;
  context: RouterDatasetContext;
  transcriptMessages: readonly Message[];
  selectedWorstFirst: readonly string[];
  evalMetrics: readonly EvalMetric[];
  metricsPerRow: MetricsPerRowRange;
  subsetsPerFork: number;
  rng: () => number;
  maxPromptChars: number;
}): SftChatRow[] {
  const { decision } = options;
  // Only usable forks are exported; `incomplete` rows may hide a passing
  // cheaper model behind an unresolved outcome, so their labels can't be
  // trusted.
  if (decision.label.labelStatus !== "usable") return [];
  // Two --models spellings that canonicalize to the same config would both
  // be offered against a single candidate; that's a flag mistake, not a
  // samplable variant.
  assertDistinctModelConfigs(options.selectedWorstFirst);
  const presentKeys = new Set(decision.candidates.map((candidate) => modelMatchKey(candidate.model)));
  const passingKeys = new Set((decision.label.passingModels ?? []).map((model) => modelMatchKey(model)));
  const offeredBase = options.selectedWorstFirst.filter((id) => presentKeys.has(modelMatchKeyOfId(id)));
  const passing = new Set(offeredBase.filter((id) => passingKeys.has(modelMatchKeyOfId(id))));
  const variants = sampleOfferedVariants({
    selectedWorstFirst: offeredBase,
    passing,
    subsetsPerFork: options.subsetsPerFork,
    rng: options.rng,
  });
  if (variants.length === 0) return [];

  // Budget the whole user prompt, not just the transcript: measure the
  // non-transcript prefix (model list, evals, agent system prompt, tools)
  // at its longest — full offered list, all metrics scored per model, and
  // maximum-width score strings — and give the transcript what remains.
  const promptOverhead = buildUserPrompt({
    offeredModels: offeredBase,
    evals: Object.fromEntries(
      offeredBase.map((id) => [id, Object.fromEntries(options.evalMetrics.map((metric) => [metric.key, 0.985]))]),
    ),
    evalsSection: evalsSection(options.evalMetrics),
    context: options.context,
    transcript: "",
  }).length;
  const transcriptBudget = options.maxPromptChars - promptOverhead;
  if (transcriptBudget < 2000) {
    throw new Error(
      `--max-prompt-chars ${options.maxPromptChars} leaves only ${transcriptBudget} chars for the transcript after a ${promptOverhead}-char prompt prefix; raise the cap`,
    );
  }
  const transcript = renderTranscript(options.transcriptMessages, { maxTranscriptChars: transcriptBudget });

  return variants.map((variant) => {
    const label = weakestPassingLabel(variant.offeredModels, passing);
    if (!label) throw new Error(`No passing model in variant for ${decision.decisionId}`);
    const labelRef = parseModelConfigId(label);
    const rowMetrics = sampleMetricSubset(options.evalMetrics, sampleMetricCount(options.metricsPerRow, options.rng), options.rng);
    return {
      messages: [
        { role: "system", content: ROUTER_SYSTEM_PROMPT },
        {
          role: "user",
          content: buildUserPrompt({
            offeredModels: variant.offeredModels,
            evals: jitteredRowEvals(rowMetrics, variant.offeredModels, options.rng),
            evalsSection: evalsSection(rowMetrics),
            context: options.context,
            transcript,
          }),
        },
        { role: "assistant", content: JSON.stringify(labelRef) },
      ],
      meta: {
        decisionId: decision.decisionId,
        taskId: decision.taskId,
        turn: decision.turn,
        offeredModels: variant.offeredModels,
        label,
        variant: variant.variant,
        evalMetrics: rowMetrics.map((metric) => metric.key),
      },
    };
  });
}

// All rows from one task land in the same split. Task ids are sorted before
// shuffling so the split depends only on the seed, not input order.
export function splitTaskIds(taskIds: readonly string[], valFraction: number, rng: Rng): Set<string> {
  if (valFraction <= 0 || taskIds.length === 0) return new Set();
  const order = shuffled([...taskIds].sort(), rng);
  const valCount = Math.max(1, Math.round(order.length * valFraction));
  return new Set(order.slice(0, valCount));
}
