import test from "node:test";
import assert from "node:assert/strict";
import { mkdir, mkdtemp, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { invokeAgent } from "../packages/sdk/dist/runtime/index.js";
import { LocalRunner } from "../packages/sdk/dist/runners/index.js";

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

test("LocalRunner supports real skill loading, detached tasks, shell options, and explicit step/advance", async () => {
  const dir = await mkdtemp(path.join(os.tmpdir(), "forge-runner-features-"));
  await mkdir(path.join(dir, ".agents/skills/review"), { recursive: true });
  await writeFile(path.join(dir, ".agents/skills/review/SKILL.md"), `---\nname: review\ndescription: Review things\n---\n\nReview the provided topic.`);

  const prompts = [];
  const sessionIds = [];
  const sessionOptions = [];
  const runtimeClient = {
    async createSession(options) {
      sessionIds.push(options.sessionId);
      sessionOptions.push(options);
      return {
        id: options.sessionId,
        async prompt(text) {
          prompts.push({ sessionId: options.sessionId, text });
          return { type: "model_request", sessionId: options.sessionId, requestId: `request:${options.sessionId}`, request: { model: "test", system: "", messages: [{ role: "user", content: text }], tools: [] } };
        },
        async advance(input) {
          assert.equal(input.type, "model_response");
          return { type: "done", sessionId: options.sessionId, result: { text: input.response.text ?? input.response.content ?? "", messages: [] } };
        },
        async snapshot() {},
        async restore() {},
        async dispose() {},
      };
    },
  };
  const modelExecutor = { async call(step) { return { text: `model:${step.request.messages.at(-1).content}` }; } };
  const runner = new LocalRunner({ runtimeClient, modelExecutor, cwd: dir });
  const agent = await runner.createAgent({ sandbox: "local", cwd: dir, instructions: "Base instructions." });
  const session = await agent.createSession("s");

  assert.match(sessionOptions[0].instructions, /Base instructions\./);
  assert.match(sessionOptions[0].instructions, /Available Skills:\n- review - Review things/);
  assert.doesNotMatch(sessionOptions[0].instructions, /Review the provided topic/);

  const skill = await session.skill("review", { args: { topic: "stepping" } });
  assert.match(skill.text, /Review the provided topic/);
  assert.match(skill.text, /"topic": "stepping"/);

  const task = await session.task("research this in a child session");
  assert.equal(task.text, "model:research this in a child session");
  assert.ok(sessionIds.some((id) => id.startsWith("task:s:")), sessionIds.join(","));

  const shell = await session.shell("pwd && printf ':' && printf $FORGE_TEST", { cwd: ".", env: { FORGE_TEST: "ok" }, timeoutMs: 5_000 });
  assert.equal(shell.exitCode, 0);
  assert.match(shell.stdout, /:ok$/);

  const stepped = await session.step("manual step");
  assert.equal(stepped.type, "model_request");
  const advanced = await session.advance({ type: "model_response", requestId: stepped.requestId, response: { text: "manual done" } });
  assert.deepEqual(advanced, { type: "done", sessionId: "s", result: { text: "manual done", messages: [] } });

  assert.equal(prompts[0].sessionId, "s");
  assert.match(prompts[0].text, /Follow these skill instructions/);
});

test("LocalRunner drives tool_request steps through local tools", async () => {
  const runtimeSession = {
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
  const runtimeClient = { async createSession() { return runtimeSession; } };
  const dir = await mkdtemp(path.join(os.tmpdir(), "forge-runner-"));
  const runner = new LocalRunner({ runtimeClient, cwd: dir });
  const agent = await runner.createAgent({ sandbox: "local" });
  const session = await agent.createSession("s");
  assert.deepEqual(await session.prompt("start"), { text: "done", messages: [], raw: { type: "done", sessionId: "s", result: { text: "done", messages: [] } } });
});
