import test from "node:test";
import assert from "node:assert/strict";
import { cp, mkdtemp, symlink } from "node:fs/promises";
import { existsSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { buildForgeProject } from "../packages/sdk/dist/bundler/index.js";
import { invokeAgent } from "../packages/sdk/dist/runtime/index.js";

test("support-agent example researches in a task and answers with a real markdown skill", async () => {
  const { projectDir } = await copyExample("support-agent");
  const build = await buildForgeProject({ projectDir });

  assert.equal(build.buildManifest.name, "support-agent");
  assert.ok(existsSync(path.join(build.snapshotPath, ".agents/skills/answer-support/SKILL.md")));
  assert.ok(existsSync(path.join(build.snapshotPath, "knowledge-base/billing.md")));

  const runner = new SupportRunner();
  const result = await invokeAgent(
    { entrypoint: build.agentPath, runner },
    {
      id: "invoke-1",
      payload: {
        sessionId: "customer-123",
        message: "How do failed payment retries work?",
        cwd: projectDir,
      },
      env: {},
    },
  );

  assert.deepEqual(result, { text: "answer:Failed payments retry automatically for 7 days.", messages: [] });
  assert.equal(runner.agent.init.id, "support-invoke-1");
  assert.equal(runner.agent.init.cwd, projectDir);
  assert.equal(runner.agent.init.tools[0].name, "save_draft");
  assert.deepEqual(runner.agent.events, [
    "session:customer-123",
    "task:Search ./knowledge-base for articles relevant to this customer message and summarize the useful facts:",
    "skill:answer-support",
    "destroy",
  ]);
});

test("approval-step example uses session.step and session.advance e2e", async () => {
  const { projectDir } = await copyExample("approval-step");
  const build = await buildForgeProject({ projectDir });

  assert.equal(build.buildManifest.name, "approval-step");

  const runner = new ApprovalRunner();
  const result = await invokeAgent(
    { entrypoint: build.agentPath, runner },
    {
      payload: {
        sessionId: "review-1",
        request: "add billing retry docs",
        reviewerResponse: { text: "Approved by reviewer with docs-only scope." },
      },
      env: {},
    },
  );

  assert.deepEqual(result, {
    type: "done",
    sessionId: "review-1",
    result: { text: "Approved by reviewer with docs-only scope.", messages: [] },
  });
  assert.deepEqual(runner.agent.events, ["session:review-1", "step", "advance", "destroy"]);
});

async function copyExample(name) {
  const root = await mkdtemp(path.join(os.tmpdir(), `forge-${name}-`));
  const projectDir = path.join(root, name);
  await cp(path.resolve(`examples/${name}`), projectDir, { recursive: true });

  const workspaceNodeModules = path.resolve("node_modules");
  if (existsSync(workspaceNodeModules)) {
    await symlink(workspaceNodeModules, path.join(projectDir, "node_modules"), "dir");
  }

  return { root, projectDir };
}

class SupportRunner {
  async createAgent(init) {
    this.agent = new SupportAgent(init);
    return this.agent;
  }
}

class SupportAgent {
  events = [];
  constructor(init) { this.init = init; this.id = init.id; }
  async getSession(id = "default") {
    this.events.push(`session:${id}`);
    return new SupportSession(id, this.events);
  }
  async createSession(id = "default") { return this.getSession(id); }
  async deleteSession() {}
  async destroy() { this.events.push("destroy"); }
}

class SupportSession {
  constructor(id, events) { this.id = id; this.events = events; }
  async prompt(text) { return { text, messages: [] }; }
  async task(text) {
    this.events.push(`task:${text.split("\n")[0]}`);
    assert.match(text, /failed payment retries/i);
    return { text: "Failed payments retry automatically for 7 days.", messages: [] };
  }
  async skill(name, options) {
    this.events.push(`skill:${name}`);
    assert.equal(name, "answer-support");
    assert.deepEqual(options.args, {
      customerMessage: "How do failed payment retries work?",
      research: "Failed payments retry automatically for 7 days.",
    });
    return { text: `answer:${options.args.research}`, messages: [] };
  }
  async step() { throw new Error("unused"); }
  async advance() { throw new Error("unused"); }
  async shell() { throw new Error("unused"); }
  async delete() {}
}

class ApprovalRunner {
  async createAgent(init) {
    this.agent = new ApprovalAgent(init);
    return this.agent;
  }
}

class ApprovalAgent {
  events = [];
  constructor(init) { this.init = init; this.id = init.id ?? "approval-agent"; }
  async getSession(id = "default") {
    this.events.push(`session:${id}`);
    return new ApprovalSession(id, this.events);
  }
  async createSession(id = "default") { return this.getSession(id); }
  async deleteSession() {}
  async destroy() { this.events.push("destroy"); }
}

class ApprovalSession {
  constructor(id, events) { this.id = id; this.events = events; }
  async prompt() { throw new Error("unused"); }
  async task() { throw new Error("unused"); }
  async skill() { throw new Error("unused"); }
  async shell() { throw new Error("unused"); }
  async step(text) {
    this.events.push("step");
    assert.match(text, /add billing retry docs/);
    return {
      type: "model_request",
      sessionId: this.id,
      requestId: "request-1",
      request: { model: "test", system: "", messages: [{ role: "user", content: text }], tools: [] },
    };
  }
  async advance(input) {
    this.events.push("advance");
    assert.equal(input.type, "model_response");
    assert.equal(input.requestId, "request-1");
    return { type: "done", sessionId: this.id, result: { text: input.response.text, messages: [] } };
  }
  async delete() {}
}
