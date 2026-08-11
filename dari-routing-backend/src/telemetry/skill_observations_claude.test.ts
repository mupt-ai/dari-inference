import { expect, test } from "bun:test";

import type {
  InteractionContent,
  InteractionItem,
  InteractionOutput,
  InteractionRequest,
  ProviderIdentity,
} from "../interaction/types";
import type { HarnessConversationIdentity } from "../runtime/harness_conversation_identity";
import { claudeSkillObservations } from "./skill_observations_claude";
import { toolSkillEvents } from "./tool_observations";

const ANTHROPIC: ProviderIdentity = {
  provider: "anthropic",
  api: "anthropic-messages",
  model: "claude-sonnet-4-6",
};
const CLAUDE: HarnessConversationIdentity = {
  kind: "claude_code_session",
  value: "11111111-2222-4333-8444-555555555555",
};

test("records exact Claude Code direct skill command envelopes", () => {
  const emitted = events({
    request: request("anthropic_messages", [
      message("user", [
        { type: "text", text: "<system-reminder>context</system-reminder>" },
        { type: "text", text: claudeCommand("plugin:review", "check this") },
        { type: "text", text: claudeExpansion("/repo/.claude/skills/plugin-review", "instructions") },
      ]),
      message("system", [{ type: "text", text: "Available agents" }]),
    ]),
    output: output(ANTHROPIC),
    identity: CLAUDE,
  });

  expect(emitted).toEqual([
    skillEvent(
      "plugin:review",
      "claude:name:plugin:review",
      "anthropic_skill_activation",
      0,
    ),
  ]);
});

test("records Claude Code direct skills when the harness omits empty arguments", () => {
  const emitted = events({
    request: request("anthropic_messages", [
      message("user", [
        { type: "text", text: "<system-reminder>context</system-reminder>\n\n" },
        {
          type: "text",
          text: "<command-message>probe</command-message>\n<command-name>/probe</command-name>\n",
        },
        { type: "text", text: claudeExpansion("/repo/.claude/skills/probe", "instructions") },
      ]),
      message("system", [{ type: "text", text: "Available agents" }]),
    ]),
    output: output(ANTHROPIC),
    identity: CLAUDE,
  });

  expect(emitted).toEqual([
    skillEvent("probe", "claude:name:probe", "anthropic_skill_activation", 0),
  ]);
});

test("Claude command arguments are not split into extra skill uses", () => {
  const emitted = events({
    request: request("anthropic_messages", [message("user", [
      { type: "text", text: claudeCommand("first", "/second answer now") },
      { type: "text", text: claudeExpansion("/repo/first", "instructions") },
    ])]),
    output: output(ANTHROPIC),
    identity: CLAUDE,
  });

  expect(emitted.map((event) => event.observed_name)).toEqual(["first"]);
});

test("records multiple adjacent Claude direct skill activations", () => {
  const emitted = events({
    request: request("anthropic_messages", [message("user", [
      { type: "text", text: claudeCommand("first", "") },
      { type: "text", text: claudeExpansion("/repo/first", "first instructions") },
      { type: "text", text: claudeCommand("second", "review") },
      { type: "text", text: claudeExpansion("/repo/second", "second instructions") },
    ])]),
    output: output(ANTHROPIC),
    identity: CLAUDE,
  });

  expect(emitted.map((event) => event.observed_name)).toEqual(["first", "second"]);
  expect(emitted.map((event) => event.ordinal)).toEqual([0, 1]);
});

test("Claude direct-skill prose is not evidence without separate harness blocks", () => {
  expect(events({
    request: request("anthropic_messages", [message("user", [{
      type: "text",
      text: `${claudeCommand("probe", "")}\n${claudeExpansion("/tmp/probe", "body")}`,
    }])]),
    output: output(ANTHROPIC),
    identity: CLAUDE,
  })).toEqual([]);
});

test("historical Claude direct commands are not replayed on continuations", () => {
  expect(events({
    request: {
      ...request("anthropic_messages", [
        message("user", [
          { type: "text", text: claudeCommand("probe", "") },
          { type: "text", text: claudeExpansion("/repo/probe", "body") },
        ]),
        {
          type: "tool_call",
          callId: "toolu_1",
          kind: "function",
          name: "Read",
          input: {},
        },
        {
          type: "tool_result",
          callId: "toolu_1",
          kind: "function",
          output: "contents",
          outputShape: "string",
        },
      ]),
      requestPurpose: "tool_continuation",
    },
    output: output(ANTHROPIC),
    identity: CLAUDE,
  })).toEqual([]);
});

test("Claude Code Skill attempts remain ordinary tool calls until activation", () => {
  const emitted = events({
    request: request("anthropic_messages", [
      message("user", [{ type: "text", text: "Review this UI" }]),
    ]),
    output: output(ANTHROPIC, [{
      type: "tool_call",
      callId: "toolu_skill",
      kind: "function",
      name: "Skill",
      input: { skill: "frontend-design", args: "dashboard" },
    }]),
    identity: CLAUDE,
  });

  expect(emitted).toHaveLength(1);
  expect(emitted[0]).toMatchObject({
    event_type: "tool_call",
    tool_call_id: "toolu_skill",
    capability_id: "Skill",
    observed_name: "Skill",
    evidence_source: "model_tool_call",
  });
});

test("successful Claude Code Skill results become correlated skill uses", () => {
  const emitted = events({
    request: {
      ...request("anthropic_messages", [
        message("user", [{ type: "text", text: "Review this UI" }]),
        {
          type: "tool_call",
          callId: "toolu_skill",
          kind: "function",
          name: "Skill",
          input: { skill: "/frontend-design", args: "dashboard" },
        },
        {
          type: "tool_result",
          callId: "toolu_skill",
          kind: "function",
          output: "Launching skill: frontend-design",
          outputShape: "string",
          isError: false,
        },
        message("user", [{
          type: "text",
          text: claudeExpansion("/repo/.claude/skills/frontend-design", "instructions"),
        }]),
      ]),
      requestPurpose: "tool_continuation",
    },
    output: output(ANTHROPIC),
    identity: CLAUDE,
  });

  expect(emitted).toEqual([{
    event_type: "skill_use",
    tool_call_id: "toolu_skill",
    exchange_context_hash: null,
    capability_id: "claude:name:frontend-design",
    observed_name: "frontend-design",
    skill_version: null,
    evidence_source: "anthropic_skill_activation",
    ordinal: 0,
  }]);
});

test("mixed inline and forked Claude Skill results are both recorded", () => {
  const emitted = events({
    request: {
      ...request("anthropic_messages", [
        message("user", [{ type: "text", text: "Use both skills" }]),
        {
          type: "tool_call",
          callId: "toolu_inline",
          kind: "function",
          name: "Skill",
          input: { skill: "review" },
        },
        {
          type: "tool_call",
          callId: "toolu_fork",
          kind: "function",
          name: "Skill",
          input: { skill: "research" },
        },
        {
          type: "tool_result",
          callId: "toolu_inline",
          kind: "function",
          output: "Launching skill: review",
          outputShape: "string",
        },
        {
          type: "tool_result",
          callId: "toolu_fork",
          kind: "function",
          output: "Skill \"research\" completed (forked execution).\n\nResult:\nfindings",
          outputShape: "string",
        },
        message("user", [{
          type: "text",
          text: claudeExpansion("/repo/review", "review instructions"),
        }]),
      ]),
      requestPurpose: "tool_continuation",
    },
    output: output(ANTHROPIC),
    identity: CLAUDE,
  });

  expect(emitted.map((event) => [event.observed_name, event.tool_call_id])).toEqual([
    ["review", "toolu_inline"],
    ["research", "toolu_fork"],
  ]);
});

test("failed Claude Code Skill results do not produce skill use", () => {
  const emitted = events({
    request: {
      ...request("anthropic_messages", [
        message("user", [{ type: "text", text: "Run missing skill" }]),
        {
          type: "tool_call",
          callId: "toolu_missing",
          kind: "function",
          name: "Skill",
          input: { skill: "missing" },
        },
        {
          type: "tool_result",
          callId: "toolu_missing",
          kind: "function",
          output: "Unknown skill: missing",
          outputShape: "string",
          isError: true,
        },
        message("user", [{ type: "text", text: "Skill failed to load." }]),
      ]),
      requestPurpose: "tool_continuation",
    },
    output: output(ANTHROPIC),
    identity: CLAUDE,
  });

  expect(emitted).toEqual([]);
});

test("Claude skill capability identities stay within the persistence limit", () => {
  const accepted = "a".repeat(500);
  const rejected = "b".repeat(501);
  const confirmed = (name: string, callId: string) => events({
    request: {
      ...request("anthropic_messages", [
        message("user", [{ type: "text", text: "Run it" }]),
        {
          type: "tool_call",
          callId,
          kind: "function",
          name: "Skill",
          input: { skill: name },
        },
        {
          type: "tool_result",
          callId,
          kind: "function",
          output: `Skill \"${name}\" launched (forked execution, running in the background).`,
          outputShape: "string",
        },
      ]),
      requestPurpose: "tool_continuation",
    },
    output: output(ANTHROPIC),
    identity: CLAUDE,
  });

  expect(confirmed(accepted, "toolu_accepted")[0]?.capability_id).toHaveLength(512);
  expect(confirmed(rejected, "toolu_rejected")).toEqual([]);
});

test("Claude skill names accept plugin and directory-scoped namespaces", () => {
  const confirmed = (name: string) => events({
    request: {
      ...request("anthropic_messages", [
        message("user", [{ type: "text", text: "Run it" }]),
        {
          type: "tool_call",
          callId: "toolu_name",
          kind: "function",
          name: "Skill",
          input: { skill: name },
        },
        {
          type: "tool_result",
          callId: "toolu_name",
          kind: "function",
          output: `Skill \"${name}\" launched (forked execution, running in the background).`,
          outputShape: "string",
        },
      ]),
      requestPurpose: "tool_continuation",
    },
    output: output(ANTHROPIC),
    identity: CLAUDE,
  });

  expect(confirmed("plugin-name:review")).toHaveLength(1);
  expect(confirmed("apps/web:deploy")).toHaveLength(1);
  expect(confirmed("apps/web/deploy")).toEqual([]);
  expect(confirmed("apps//web:deploy")).toEqual([]);
});

test("records direct Claude directory-scoped skill activations", () => {
  const emitted = events({
    request: request("anthropic_messages", [message("user", [
      { type: "text", text: claudeCommand("apps/web:deploy", "staging") },
      {
        type: "text",
        text: claudeExpansion("/repo/apps/web/.claude/skills/deploy", "Deploy safely."),
      },
    ])]),
    output: output(ANTHROPIC),
    identity: CLAUDE,
  });

  expect(emitted).toEqual([
    skillEvent(
      "apps/web:deploy",
      "claude:name:apps/web:deploy",
      "anthropic_skill_activation",
      0,
    ),
  ]);
});

test("records a correlated completed Claude fork-context skill", () => {
  const emitted = events({
    request: {
      ...request("anthropic_messages", [
        message("user", [{ type: "text", text: "Run the fork probe" }]),
        {
          type: "tool_call",
          callId: "toolu_fork",
          kind: "function",
          name: "Skill",
          input: { skill: "dari-fork-probe" },
        },
        {
          type: "tool_result",
          callId: "toolu_fork",
          kind: "function",
          output: "Skill \"dari-fork-probe\" completed (forked execution).\n\nResult:\nDARI_FORK_SKILL_ACTIVE",
          outputShape: "string",
        },
      ]),
      requestPurpose: "tool_continuation",
    },
    output: output(ANTHROPIC),
    identity: CLAUDE,
  });

  expect(emitted).toEqual([{
    event_type: "skill_use",
    tool_call_id: "toolu_fork",
    exchange_context_hash: null,
    capability_id: "claude:name:dari-fork-probe",
    observed_name: "dari-fork-probe",
    skill_version: null,
    evidence_source: "anthropic_skill_activation",
    ordinal: 0,
  }]);
});

test("records a correlated background Claude fork-context skill launch", () => {
  const emitted = events({
    request: {
      ...request("anthropic_messages", [
        message("user", [{ type: "text", text: "Run the fork probe" }]),
        {
          type: "tool_call",
          callId: "toolu_fork",
          kind: "function",
          name: "Skill",
          input: { skill: "/dari-fork-probe" },
        },
        {
          type: "tool_result",
          callId: "toolu_fork",
          kind: "function",
          output: "Skill \"dari-fork-probe\" launched (forked execution, running in the background).",
          outputShape: "string",
        },
      ]),
      requestPurpose: "tool_continuation",
    },
    output: output(ANTHROPIC),
    identity: CLAUDE,
  });

  expect(emitted).toHaveLength(1);
  expect(emitted[0]).toMatchObject({
    event_type: "skill_use",
    tool_call_id: "toolu_fork",
    capability_id: "claude:name:dari-fork-probe",
  });
});

test("historical Claude fork confirmations are not replayed", () => {
  expect(events({
    request: {
      ...request("anthropic_messages", [
        message("user", [{ type: "text", text: "Run the fork probe" }]),
        {
          type: "tool_call",
          callId: "toolu_fork",
          kind: "function",
          name: "Skill",
          input: { skill: "dari-fork-probe" },
        },
        {
          type: "tool_result",
          callId: "toolu_fork",
          kind: "function",
          output: "Skill \"dari-fork-probe\" completed (forked execution).\n\nResult:\nDARI_FORK_SKILL_ACTIVE",
          outputShape: "string",
        },
        message("assistant", [{ type: "text", text: "DARI_FORK_SKILL_ACTIVE" }]),
        message("user", [{ type: "text", text: "Continue" }]),
      ]),
      requestPurpose: "tool_continuation",
    },
    output: output(ANTHROPIC),
    identity: CLAUDE,
  })).toEqual([]);
});

test("sequential Claude Skill confirmations retain each exact call id", () => {
  const emitted = events({
    request: {
      ...request("anthropic_messages", [
        message("user", [{ type: "text", text: "Use both skills" }]),
        {
          type: "tool_call",
          callId: "toolu_first",
          kind: "function",
          name: "Skill",
          input: { skill: "first" },
        },
        {
          type: "tool_call",
          callId: "toolu_second",
          kind: "function",
          name: "Skill",
          input: { skill: "second" },
        },
        {
          type: "tool_result",
          callId: "toolu_first",
          kind: "function",
          output: "Launching skill: first",
          outputShape: "string",
        },
        message("user", [{ type: "text", text: claudeExpansion("/repo/first", "body") }]),
        {
          type: "tool_result",
          callId: "toolu_second",
          kind: "function",
          output: "Launching skill: second",
          outputShape: "string",
        },
        message("user", [{
          type: "text",
          text: "Skill /second is already loaded above; instructions unchanged. Arguments: again",
        }]),
      ]),
      requestPurpose: "tool_continuation",
    },
    output: output(ANTHROPIC),
    identity: CLAUDE,
  });

  expect(emitted.map((event) => [event.observed_name, event.tool_call_id])).toEqual([
    ["first", "toolu_first"],
    ["second", "toolu_second"],
  ]);
  expect(emitted.map((event) => event.ordinal)).toEqual([0, 1]);
});

test("Claude already-loaded confirmation may omit an arguments suffix", () => {
  const emitted = events({
    request: {
      ...request("anthropic_messages", [
        message("user", [{ type: "text", text: "Use review" }]),
        {
          type: "tool_call",
          callId: "toolu_review",
          kind: "function",
          name: "Skill",
          input: { skill: "review" },
        },
        {
          type: "tool_result",
          callId: "toolu_review",
          kind: "function",
          output: "Launching skill: review",
          outputShape: "string",
        },
        message("user", [{
          type: "text",
          text: "Skill /review is already loaded above; instructions unchanged.",
        }]),
      ]),
      requestPurpose: "tool_continuation",
    },
    output: output(ANTHROPIC),
    identity: CLAUDE,
  });

  expect(emitted).toHaveLength(1);
  expect(emitted[0]).toMatchObject({
    event_type: "skill_use",
    tool_call_id: "toolu_review",
    capability_id: "claude:name:review",
  });
});

test("grouped parallel Claude Skill confirmations retain each exact call id", () => {
  const emitted = events({
    request: {
      ...request("anthropic_messages", [
        message("user", [{ type: "text", text: "Use both skills" }]),
        {
          type: "tool_call",
          callId: "toolu_first",
          kind: "function",
          name: "Skill",
          input: { skill: "first" },
        },
        {
          type: "tool_call",
          callId: "toolu_second",
          kind: "function",
          name: "Skill",
          input: { skill: "second" },
        },
        {
          type: "tool_result",
          callId: "toolu_first",
          kind: "function",
          output: "Launching skill: first",
          outputShape: "string",
        },
        {
          type: "tool_result",
          callId: "toolu_second",
          kind: "function",
          output: "Launching skill: second",
          outputShape: "string",
        },
        message("user", [
          { type: "text", text: claudeExpansion("/repo/first", "first body") },
          { type: "text", text: claudeExpansion("/repo/second", "second body") },
        ]),
      ]),
      requestPurpose: "tool_continuation",
    },
    output: output(ANTHROPIC),
    identity: CLAUDE,
  });

  expect(emitted.map((event) => [event.observed_name, event.tool_call_id])).toEqual([
    ["first", "toolu_first"],
    ["second", "toolu_second"],
  ]);
  expect(emitted.map((event) => event.ordinal)).toEqual([0, 1]);
});

test("parallel Claude activations of the same skill remain distinct uses", () => {
  const emitted = events({
    request: {
      ...request("anthropic_messages", [
        message("user", [{ type: "text", text: "Use review twice" }]),
        {
          type: "tool_call",
          callId: "toolu_review_first",
          kind: "function",
          name: "Skill",
          input: { skill: "review", args: "backend" },
        },
        {
          type: "tool_call",
          callId: "toolu_review_second",
          kind: "function",
          name: "Skill",
          input: { skill: "review", args: "frontend" },
        },
        {
          type: "tool_result",
          callId: "toolu_review_first",
          kind: "function",
          output: "Launching skill: review",
          outputShape: "string",
        },
        {
          type: "tool_result",
          callId: "toolu_review_second",
          kind: "function",
          output: "Launching skill: review",
          outputShape: "string",
        },
        message("user", [
          { type: "text", text: claudeExpansion("/repo/review", "body") },
          { type: "text", text: claudeExpansion("/repo/review", "body") },
        ]),
      ]),
      requestPurpose: "tool_continuation",
    },
    output: output(ANTHROPIC),
    identity: CLAUDE,
  });

  expect(emitted.map((event) => event.tool_call_id)).toEqual([
    "toolu_review_first",
    "toolu_review_second",
  ]);
  expect(emitted.map((event) => event.capability_id)).toEqual([
    "claude:name:review",
    "claude:name:review",
  ]);
});

test("Claude activation collection stops at the telemetry limit", () => {
  const count = 1_005;
  const calls: InteractionItem[] = Array.from({ length: count }, (_, index) => ({
    type: "tool_call" as const,
    callId: `toolu_skill_${index}`,
    kind: "function" as const,
    name: "Skill",
    input: { skill: `skill-${index}` },
  }));
  const results: InteractionItem[] = Array.from({ length: count }, (_, index) => ({
    type: "tool_result" as const,
    callId: `toolu_skill_${index}`,
    kind: "function" as const,
    output: `Launching skill: skill-${index}`,
    outputShape: "string" as const,
  }));
  const expansions: InteractionContent[] = Array.from({ length: count }, (_, index) => ({
    type: "text" as const,
    text: claudeExpansion(`/repo/skill-${index}`, "body"),
  }));
  const observed = claudeSkillObservations({
    ...request("anthropic_messages", [
      message("user", [{ type: "text", text: "Use every skill" }]),
      ...calls,
      ...results,
      message("user", expansions),
    ]),
    requestPurpose: "tool_continuation",
  }, 1_000);

  expect(observed).toHaveLength(1_000);
  expect(observed[0]?.observedName).toBe("skill-0");
  expect(observed.at(-1)?.observedName).toBe("skill-999");
});

test("generic Anthropic clients do not turn a tool named Skill into skill analytics", () => {
  const emitted = events({
    request: request("anthropic_messages", [
      message("user", [{ type: "text", text: "Run it" }]),
    ]),
    output: output(ANTHROPIC, [{
      type: "tool_call",
      callId: "toolu_skill",
      kind: "function",
      name: "Skill",
      input: { skill: "frontend-design" },
    }]),
  });

  expect(emitted).toHaveLength(1);
  expect(emitted[0]).toMatchObject({
    event_type: "tool_call",
    capability_id: "Skill",
    evidence_source: "model_tool_call",
  });
});

test("malformed Claude Skill calls remain ordinary tool calls", () => {
  const emitted = events({
    request: request("anthropic_messages", [
      message("user", [{ type: "text", text: "Run it" }]),
    ]),
    output: output(ANTHROPIC, [{
      type: "tool_call",
      callId: "toolu_skill",
      kind: "function",
      name: "Skill",
      input: { skill: "frontend-design", unexpected: true },
    }]),
    identity: CLAUDE,
  });

  expect(emitted[0]).toMatchObject({
    event_type: "tool_call",
    capability_id: "Skill",
  });
});

test("input skills and output tools share one collision-free ordinal timeline", () => {
  const emitted = events({
    request: request("anthropic_messages", [message("user", [
      { type: "text", text: claudeCommand("probe", "") },
      { type: "text", text: claudeExpansion("/repo/probe", "body") },
    ])]),
    output: output(ANTHROPIC, [
      message("assistant", [{ type: "text", text: "Using it" }]),
      {
        type: "tool_call",
        callId: "toolu_read",
        kind: "function",
        name: "Read",
        input: {},
      },
    ]),
    identity: CLAUDE,
  });

  expect(emitted.map((event) => event.ordinal)).toEqual([0, 2]);
  expect(new Set(emitted.map((event) => event.ordinal)).size).toBe(2);
});

test("ZDR suppresses named skill events", () => {
  expect(events({
    request: request("anthropic_messages", [message("user", [
      { type: "text", text: claudeCommand("probe", "") },
      { type: "text", text: claudeExpansion("/repo/probe", "body") },
    ])]),
    output: output(ANTHROPIC),
    identity: CLAUDE,
    zdr: true,
  })).toEqual([]);
});

function events(args: {
  request: InteractionRequest;
  output: InteractionOutput;
  identity?: HarnessConversationIdentity;
  zdr?: boolean;
}) {
  return toolSkillEvents({
    routerId: "rtr_1",
    request: args.request,
    output: args.output,
    harnessConversationIdentity: args.identity,
    zdr: args.zdr ?? false,
  });
}

function request(
  sourceProtocol: InteractionRequest["sourceProtocol"],
  items: InteractionItem[],
): InteractionRequest {
  return {
    sourceProtocol,
    items,
    tools: [],
    generation: {},
    stream: true,
  };
}

function output(
  source: ProviderIdentity,
  items: InteractionOutput["items"] = [
    message("assistant", [{ type: "text", text: "done" }]),
  ],
): InteractionOutput {
  return {
    source,
    items,
    createdAtMs: 1,
    usage: {
      input: 1,
      output: 1,
      cacheRead: 0,
      cacheWrite: 0,
      totalTokens: 2,
      cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
    },
    stopReason: "stop",
  };
}

function message(
  role: "system" | "developer" | "user" | "assistant",
  content: InteractionContent[],
  clientTurnId?: string,
): Extract<InteractionItem, { type: "message" }> {
  return {
    type: "message",
    role,
    content,
    contentShape: "parts",
    ...(clientTurnId === undefined ? {} : { clientTurnId }),
  };
}

function claudeCommand(name: string, args: string): string {
  return `<command-message>${name}</command-message>\n<command-name>/${name}</command-name>\n<command-args>${args}</command-args>\n`;
}

function claudeExpansion(path: string, body: string): string {
  return `Base directory for this skill: ${path}\n\n${body}`;
}

function skillEvent(
  name: string,
  capabilityId: string,
  evidenceSource: "codex_explicit_injection" | "anthropic_skill_activation",
  ordinal: number,
) {
  return {
    event_type: "skill_use" as const,
    tool_call_id: null,
    exchange_context_hash: null,
    capability_id: capabilityId,
    observed_name: name,
    skill_version: null,
    evidence_source: evidenceSource,
    ordinal,
  };
}
