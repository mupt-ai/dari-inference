import { expect, test } from "bun:test";

import type {
  InteractionItem,
  InteractionRequest,
} from "../interaction/types";
import { piStyleExplicitSkillObservations } from "./skill_observations_chat";
import { toolSkillEvents } from "./tool_observations";

const EXPANDED_SKILL = `<skill name="openai-docs" location="/tmp/skills/openai-docs/SKILL.md">
References are relative to /tmp/skills/openai-docs.

Use official OpenAI documentation and cite sources.
</skill>`;

test("records the latest exact Pi-style skill command expansion", () => {
  expect(events([user(EXPANDED_SKILL)])).toEqual([{
    event_type: "skill_use",
    tool_call_id: null,
    exchange_context_hash: null,
    capability_id: "unattributed:name:openai-docs",
    observed_name: "openai-docs",
    skill_version: null,
    evidence_source: "skill_command_expansion",
    ordinal: 0,
  }]);
});

test("accepts Pi skill arguments following the expansion", () => {
  expect(events([user(`${EXPANDED_SKILL}\n\nexplain Responses streaming`)]))
    .toHaveLength(1);
});

test("accepts Pi skill arguments containing a literal closing tag", () => {
  expect(events([user(
    `${EXPANDED_SKILL}\n\nExplain this literal:\n</skill>\nand continue`,
  )])).toHaveLength(1);
});

test("accepts an exact Pi skill expansion alongside an attached image", () => {
  expect(events([{
    type: "message",
    role: "user",
    content: [
      { type: "text", text: EXPANDED_SKILL },
      { type: "image", url: "data:image/png;base64,AA==" },
    ],
    contentShape: "parts",
  }])).toHaveLength(1);
});

test("records every exact expansion in Pi's current steering batch", () => {
  const secondSkill = EXPANDED_SKILL
    .replaceAll("openai-docs", "review-guide")
    .replace(
      "Use official OpenAI documentation and cite sources.",
      "Review the requested implementation.",
    );
  expect(events([
    user(EXPANDED_SKILL),
    user("Focus on correctness."),
    user(secondSkill),
  ])).toEqual([
    expect.objectContaining({
      capability_id: "unattributed:name:openai-docs",
      ordinal: 0,
    }),
    expect.objectContaining({
      capability_id: "unattributed:name:review-guide",
      ordinal: 1,
    }),
  ]);
});

test("accepts skill instructions containing a literal closing tag", () => {
  const skillWithDelimiter = EXPANDED_SKILL.replace(
    "Use official OpenAI documentation and cite sources.",
    "Document this literal delimiter:\n</skill>\nThen continue.",
  );
  expect(events([user(skillWithDelimiter)])).toHaveLength(1);
});

test("does not replay a historical expansion during a tool continuation", () => {
  expect(events([
    user(EXPANDED_SKILL),
    {
      type: "tool_call",
      callId: "call_1",
      kind: "function",
      name: "read",
      input: { path: "README.md" },
    },
    {
      type: "tool_result",
      callId: "call_1",
      kind: "function",
      output: "contents",
      outputShape: "string",
    },
  ], "tool_continuation")).toEqual([]);
});

test.each([
  ["ordinary user text", "Use the openai-docs skill"],
  ["missing relative-reference header", EXPANDED_SKILL.replace(
    "References are relative to /tmp/skills/openai-docs.\n\n",
    "",
  )],
  ["empty body", EXPANDED_SKILL.replace(
    "Use official OpenAI documentation and cite sources.",
    "",
  )],
  ["trailing non-argument text", `${EXPANDED_SKILL}\ntrailing`],
  ["unsafe skill name", EXPANDED_SKILL.replace("openai-docs", "../secrets")],
  ["overlong skill name", EXPANDED_SKILL.replace("openai-docs", "a".repeat(65))],
] as const)("rejects %s", (_case, text) => {
  expect(events([user(text)])).toEqual([]);
});

test("does not inspect an expansion from a completed earlier turn", () => {
  expect(events([
    user(EXPANDED_SKILL),
    assistant("Done."),
    user("follow up"),
  ])).toEqual([]);
});

test("counts an exact manually supplied Pi wrapper as unattributed evidence", () => {
  expect(events([user(EXPANDED_SKILL)])).toEqual([
    expect.objectContaining({
      capability_id: "unattributed:name:openai-docs",
      evidence_source: "skill_command_expansion",
    }),
  ]);
});

test("does not emit named skill analytics under ZDR", () => {
  expect(toolSkillEvents({
    routerId: "rtr_1",
    request: request([user(EXPANDED_SKILL)]),
    output: undefined,
    zdr: true,
  })).toEqual([]);
});

function events(
  items: InteractionItem[],
  requestPurpose?: InteractionRequest["requestPurpose"],
) {
  return toolSkillEvents({
    routerId: "rtr_1",
    request: request(items, requestPurpose),
    output: undefined,
    zdr: false,
  });
}

function request(
  items: InteractionItem[],
  requestPurpose?: InteractionRequest["requestPurpose"],
): InteractionRequest {
  return {
    sourceProtocol: "openai_chat",
    requestPurpose,
    items,
    tools: [],
    generation: {},
    stream: false,
  };
}

function user(text: string): InteractionItem {
  return {
    type: "message",
    role: "user",
    content: [{ type: "text", text }],
    contentShape: "string",
  };
}

function assistant(text: string): InteractionItem {
  return {
    type: "message",
    role: "assistant",
    content: [{ type: "text", text }],
    contentShape: "string",
  };
}
