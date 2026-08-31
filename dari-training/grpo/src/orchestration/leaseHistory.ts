import type { AgentMessage } from "@earendil-works/pi-agent-core";
import type { SelectorLeaseHistoryEntry } from "@mupt-ai/dari-router/policy-engine";

import type { JsonValue } from "../types.js";
import type { GrpoTurnDecision } from "./turnSelector.js";

const MAX_HISTORY_LEASES = 3;
const MAX_OBSERVATION_CHARS = 3_000;
const TEST_COMMAND = /(?:^|\s)(?:bun|npm|pnpm|yarn|uv|pytest|cargo|go|make|npx|bash)\b[^\n]*(?:test|check|lint|typecheck|vet|build)/i;

type CompletedTurn = {
  assistant: Extract<AgentMessage, { role: "assistant" }>;
  toolResults: Array<Extract<AgentMessage, { role: "toolResult" }>>;
};

export function leaseHistoryForTurn(args: {
  decisions: readonly GrpoTurnDecision[];
  messages: readonly AgentMessage[];
  turnIndex: number;
}): SelectorLeaseHistoryEntry[] {
  const turns = completedTurns(args.messages);
  return args.decisions
    .filter((decision) => decision.turnIndex < args.turnIndex)
    .slice(-MAX_HISTORY_LEASES)
    .map((decision, historyIndex, visibleDecisions) => {
      const nextDecision = visibleDecisions[historyIndex + 1];
      const requestedTurns = decision.leaseTurns ?? 1;
      const endTurn = Math.min(
        args.turnIndex,
        decision.turnIndex + requestedTurns,
        nextDecision?.turnIndex ?? Number.POSITIVE_INFINITY,
      );
      const completed = Math.max(0, endTurn - decision.turnIndex);
      const observedTurns = turns.slice(decision.turnIndex, endTurn);
      return leaseObservation(decision, requestedTurns, completed, observedTurns);
    });
}

function leaseObservation(
  decision: GrpoTurnDecision,
  requestedTurns: number,
  completedTurnsCount: number,
  turns: readonly CompletedTurn[],
): SelectorLeaseHistoryEntry {
  const toolResults = turns.flatMap((turn) => turn.toolResults);
  const calls = turns.flatMap((turn) =>
    turn.assistant.content.flatMap((block) => block.type === "toolCall" ? [block] : []),
  );
  const resultByCall = new Map(toolResults.map((result) => [result.toolCallId, result]));
  const lastCall = calls.at(-1);
  const lastResult = lastCall === undefined ? undefined : resultByCall.get(lastCall.id);
  const files = new Set<string>();
  let bashObserved = false;
  for (const call of calls) {
    if (call.name === "bash") bashObserved = true;
    if (call.name !== "write" && call.name !== "edit") continue;
    if (resultByCall.get(call.id)?.isError === true) continue;
    const path = filePath(call.arguments);
    if (path !== null) files.add(path);
  }
  const testCall = [...calls].reverse().find((call) =>
    call.name === "bash" && TEST_COMMAND.test(command(call.arguments)),
  );
  const testResult = testCall === undefined ? undefined : resultByCall.get(testCall.id);
  const lastAssistant = turns.at(-1)?.assistant;
  const thought = lastAssistant?.content
    .flatMap((block) => block.type === "thinking" ? [block.thinking] : [])
    .join("\n")
    .trim() ?? "";

  return {
    candidate: {
      model: decision.candidate.model,
      thinking_level: decision.candidate.reasoningEffort as SelectorLeaseHistoryEntry["candidate"]["thinking_level"],
    },
    requested_turns: requestedTurns,
    completed_turns: completedTurnsCount,
    rationale: truncate(decision.sample.reasoning ?? ""),
    last_agent_thought: thought.length === 0 ? null : truncate(thought),
    last_tool_call: lastCall === undefined
      ? null
      : { name: lastCall.name, arguments: compactJson(lastCall.arguments) },
    last_tool_result: lastResult === undefined ? null : compactJson(lastResult.content),
    tool_errors: toolResults.filter((result) => result.isError).length,
    // Bash can mutate arbitrary paths, so an exact count is unavailable once
    // it appears. Never turn incomplete instrumentation into a fake zero.
    files_changed: bashObserved ? null : files.size,
    tests: testCall === undefined
      ? null
      : {
          command: truncate(command(testCall.arguments)),
          status: testResult === undefined
            ? "unknown"
            : testResult.isError
              ? "failed"
              : "passed",
          result: testResult === undefined ? null : compactJson(testResult.content),
        },
  };
}

function completedTurns(messages: readonly AgentMessage[]): CompletedTurn[] {
  const turns: CompletedTurn[] = [];
  let current: CompletedTurn | undefined;
  for (const message of messages) {
    if (message.role === "assistant") {
      current = { assistant: message, toolResults: [] };
      turns.push(current);
    } else if (message.role === "toolResult" && current !== undefined) {
      current.toolResults.push(message);
    }
  }
  return turns;
}

function filePath(value: unknown): string | null {
  if (!isRecord(value)) return null;
  const path = value["path"] ?? value["file_path"];
  return typeof path === "string" && path.length > 0 ? path : null;
}

function command(value: unknown): string {
  if (!isRecord(value)) return "";
  const command = value["command"];
  return typeof command === "string" ? command : "";
}

function compactJson(value: unknown): JsonValue {
  const serialized = JSON.stringify(value) ?? "null";
  if (serialized.length <= MAX_OBSERVATION_CHARS) {
    return JSON.parse(serialized) as JsonValue;
  }
  return `${serialized.slice(0, MAX_OBSERVATION_CHARS)}…`;
}

function truncate(value: string): string {
  return value.length <= MAX_OBSERVATION_CHARS
    ? value
    : `${value.slice(0, MAX_OBSERVATION_CHARS)}…`;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
