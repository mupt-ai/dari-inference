import test from "node:test";
import assert from "node:assert/strict";
import { mkdtemp, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { invokeAgent } from "../packages/runtime/dist/index.js";
import { LocalRunner } from "../packages/runners/dist/index.js";

class FakeRunnerAgent {
  constructor(id) { this.id = id; }
  async getSession(id = "default") { return this.createSession(id); }
  async createSession(id = "default") {
    return {
      id,
      prompt: async (text) => ({ text: `echo:${text}`, messages: [] }),
      step: async () => ({ type: "done", sessionId: id, result: { text: "step", messages: [] } }),
      advance: async () => ({ type: "done", sessionId: id, result: { text: "advance", messages: [] } }),
      skill: async (name) => ({ text: name, messages: [] }),
      task: async (text) => ({ text, messages: [] }),
      shell: async () => ({ stdout: "", stderr: "", exitCode: 0 }),
      delete: async () => {},
    };
  }
  async deleteSession() {}
  async destroy() {}
}

class FakeRunner {
  async createAgent(options) { return new FakeRunnerAgent(options.id ?? "fake-agent"); }
}

test("invokeAgent loads a default export and wires init through the runner", async () => {
  const dir = await mkdtemp(path.join(os.tmpdir(), "forge-runtime-"));
  const entrypoint = path.join(dir, "agent.mjs");
  await writeFile(entrypoint, `export default async ({ init, payload }) => { const agent = await init({ id: "agent" }); const session = await agent.session(payload.sessionId); return session.prompt(payload.message); };\n`);
  const result = await invokeAgent({ entrypoint, runner: new FakeRunner() }, { payload: { sessionId: "s", message: "hello" } });
  assert.deepEqual(result, { text: "echo:hello", messages: [] });
});

test("LocalRunner drives tool_request steps through local tools", async () => {
  const piSession = {
    id: "s",
    async prompt() { return { type: "tool_request", sessionId: "s", requestId: "r1", request: { toolCallId: "tc1", name: "write", args: { path: "out.txt", content: "ok" }, source: "builtin" } }; },
    async advance(input) {
      assert.equal(input.type, "tool_result");
      assert.equal(input.result, "ok");
      return { type: "done", sessionId: "s", result: { text: "done", messages: [] } };
    },
    async snapshot() {},
    async restore() {},
    async dispose() {},
  };
  const piClient = { async createSession() { return piSession; } };
  const dir = await mkdtemp(path.join(os.tmpdir(), "forge-runner-"));
  const runner = new LocalRunner({ piClient, cwd: dir });
  const agent = await runner.createAgent({ sandbox: "local" });
  const session = await agent.createSession("s");
  assert.deepEqual(await session.prompt("start"), { text: "done", messages: [], raw: { type: "done", sessionId: "s", result: { text: "done", messages: [] } } });
});
