import { expect, test } from "bun:test";

import {
  scopedHarnessConversationId,
  type HarnessConversationScope,
} from "./harness_conversation_identity";

const SCOPE: HarnessConversationScope = {
  organizationId: "org_1",
  routerId: "rtr_canonical",
  apiKeyId: "oak_1",
  attributedUserId: "usr_1",
};

const THREAD_ID = "019f930c-1ddf-7692-9c16-d09acb4e98fb";

test("scoped conversation ids are deterministic, opaque, and tenant-bound", () => {
  const identity = { kind: "codex_thread", value: THREAD_ID } as const;
  const first = scopedHarnessConversationId({
    identity,
    sourceProtocol: "openai_responses",
    scope: SCOPE,
  });
  const repeated = scopedHarnessConversationId({
    identity,
    sourceProtocol: "openai_responses",
    scope: SCOPE,
  });
  const otherKey = scopedHarnessConversationId({
    identity,
    sourceProtocol: "openai_responses",
    scope: { ...SCOPE, apiKeyId: "oak_2" },
  });
  const otherProtocol = scopedHarnessConversationId({
    identity,
    sourceProtocol: "anthropic_messages",
    scope: SCOPE,
  });
  const otherOrganization = scopedHarnessConversationId({
    identity,
    sourceProtocol: "openai_responses",
    scope: { ...SCOPE, organizationId: "org_2" },
  });
  const otherRouter = scopedHarnessConversationId({
    identity,
    sourceProtocol: "openai_responses",
    scope: { ...SCOPE, routerId: "rtr_other" },
  });

  expect(first).toBe(repeated);
  expect(first).toMatch(/^hconv_[0-9a-f]{58}$/);
  // The id doubles as the provider prompt_cache_key when the caller sends
  // none; OpenAI rejects keys longer than 64 characters.
  expect(first.length).toBeLessThanOrEqual(64);
  expect(first).not.toContain(identity.value);
  expect(otherKey).not.toBe(first);
  expect(otherProtocol).not.toBe(first);
  expect(otherOrganization).not.toBe(first);
  expect(otherRouter).not.toBe(first);
});

test("request-scoped conversation ids are unique without changing the base identity", () => {
  const identity = { kind: "claude_code_session", value: THREAD_ID } as const;
  const base = scopedHarnessConversationId({
    identity,
    sourceProtocol: "anthropic_messages",
    scope: SCOPE,
  });
  const first = scopedHarnessConversationId({
    identity,
    sourceProtocol: "anthropic_messages",
    scope: SCOPE,
    requestInstanceId: "request-1",
  });
  const repeated = scopedHarnessConversationId({
    identity,
    sourceProtocol: "anthropic_messages",
    scope: SCOPE,
    requestInstanceId: "request-1",
  });
  const second = scopedHarnessConversationId({
    identity,
    sourceProtocol: "anthropic_messages",
    scope: SCOPE,
    requestInstanceId: "request-2",
  });

  expect(first).toBe(repeated);
  expect(first).not.toBe(base);
  expect(second).not.toBe(first);
});

test("Claude Code subagents are separate from their parent and each other", () => {
  const main = scopedHarnessConversationId({
    identity: { kind: "claude_code_session", value: THREAD_ID },
    sourceProtocol: "anthropic_messages",
    scope: SCOPE,
  });
  const firstSubagent = scopedHarnessConversationId({
    identity: {
      kind: "claude_code_session",
      value: THREAD_ID,
      agentId: "a176918a3b6ce544b",
    },
    sourceProtocol: "anthropic_messages",
    scope: SCOPE,
  });
  const repeatedSubagent = scopedHarnessConversationId({
    identity: {
      kind: "claude_code_session",
      value: THREAD_ID,
      agentId: "a176918a3b6ce544b",
    },
    sourceProtocol: "anthropic_messages",
    scope: SCOPE,
  });
  const otherSubagent = scopedHarnessConversationId({
    identity: {
      kind: "claude_code_session",
      value: THREAD_ID,
      agentId: "b176918a3b6ce544b",
    },
    sourceProtocol: "anthropic_messages",
    scope: SCOPE,
  });

  expect(firstSubagent).toBe(repeatedSubagent);
  expect(firstSubagent).not.toBe(main);
  expect(otherSubagent).not.toBe(firstSubagent);
});

test("runtime-token identities are scoped to their effective user or organization", () => {
  const identity = { kind: "claude_code_session", value: THREAD_ID } as const;
  const user = scopedHarnessConversationId({
    identity,
    sourceProtocol: "anthropic_messages",
    scope: { ...SCOPE, apiKeyId: null },
  });
  const otherUser = scopedHarnessConversationId({
    identity,
    sourceProtocol: "anthropic_messages",
    scope: { ...SCOPE, apiKeyId: null, attributedUserId: "usr_2" },
  });
  const organizationRuntime = scopedHarnessConversationId({
    identity,
    sourceProtocol: "anthropic_messages",
    scope: { ...SCOPE, apiKeyId: null, attributedUserId: null },
  });

  expect(otherUser).not.toBe(user);
  expect(organizationRuntime).not.toBe(user);
});
