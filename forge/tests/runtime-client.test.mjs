import test from "node:test";
import assert from "node:assert/strict";
import { normalizeStep } from "../packages/sdk/dist/runtime-client/index.js";

test("normalizeStep maps model requests into Forge-owned protocol", () => {
  const step = normalizeStep({ type: "model_request", requestId: "r1", request: { model: "m", system: "s", messages: [], tools: [] } }, "session");
  assert.equal(step.type, "model_request");
  assert.equal(step.sessionId, "session");
  assert.equal(step.requestId, "r1");
  assert.equal(step.request.model, "m");
});

test("normalizeStep maps tool requests and done results", () => {
  const tool = normalizeStep({ type: "tool_request", requestId: "r2", request: { toolCallId: "tc", name: "read", args: { path: "x" }, source: "extension", extensionId: "ext" } }, "s");
  assert.equal(tool.type, "tool_request");
  assert.equal(tool.request.source, "extension");
  assert.equal(tool.request.extensionId, "ext");

  const done = normalizeStep({ type: "done", result: { text: "finished", messages: [] } }, "s");
  assert.equal(done.type, "done");
  assert.equal(done.result.text, "finished");
});
