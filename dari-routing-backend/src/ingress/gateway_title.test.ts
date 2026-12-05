import { expect, test } from "bun:test";

import { syncedTitleTask } from "./gateway";

const row = (interaction: object, extra: Record<string, unknown> = {}) => ({
  client_request_json: JSON.stringify({ tools: [], generation: {}, stream: false, ...interaction }),
  ...extra,
});
const user = (text: string, clientTurnId?: string) => ({
  type: "message",
  role: "user",
  content: [{ type: "text", text }],
  contentShape: "string",
  ...(clientTurnId === undefined ? {} : { clientTurnId }),
});
const toolResult = { type: "tool_result", callId: "c1", output: "ok" };

test("a synced tool continuation can still name its conversation", () => {
  const task = syncedTitleTask(row({ sourceProtocol: "openai_chat", items: [user("Fix the login bug"), toolResult] }));
  expect(task?.context).toEqual([{ source: "user_message", excerpt: "Fix the login bug" }]);
});

test("a synced Codex request titles from its user turn, not injected harness text", () => {
  const task = syncedTitleTask(
    row({
      sourceProtocol: "openai_responses",
      items: [user("<environment_context>cwd</environment_context>", "turn-1"), user("Fix the login bug", "turn-1")],
    }),
  );
  expect(task?.context).toEqual([{ source: "user_message", excerpt: "Fix the login bug" }]);
});

test("a row with no retained request, or a ZDR one, is not titled", () => {
  expect(syncedTitleTask({ client_request_json: null })).toBeNull();
  expect(syncedTitleTask(row({ sourceProtocol: "openai_chat", items: [user("hi")] }, { zdr: true }))).toBeNull();
  expect(syncedTitleTask({ client_request_json: "not json" })).toBeNull();
});
