import test from "node:test";
import assert from "node:assert/strict";
import { cp, mkdtemp, realpath } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { SandboxRuntimeClient } from "../packages/sdk/dist/runtime-client/index.js";
import { LocalSandbox } from "../packages/sdk/dist/tools/index.js";

test("SandboxRuntimeClient runs the runtime session implementation inside the sandbox over HTTP", async () => {
  const dir = await mkdtemp(path.join(os.tmpdir(), "forge-sandbox-runtime-"));
  const runtimeDir = path.join(dir, "fake-steppable-runtime");
  await cp(path.resolve("tests/fixtures/fake-steppable-runtime"), runtimeDir, { recursive: true });

  const sandbox = new LocalSandbox(dir);
  const client = new SandboxRuntimeClient(sandbox, pathToFileURL(path.join(runtimeDir, "index.js")).href);
  const session = await client.createSession({ sessionId: "s", cwd: "/workspace", instructions: "system with skill summaries" });

  const inside = JSON.parse(await sandbox.readFile("inside-runtime.txt"));
  assert.equal(inside.cwd, await realpath(dir));
  assert.equal(inside.options.cwd, "/workspace");
  assert.equal(inside.options.instructions, "system with skill summaries");

  const step = await session.prompt("hello");
  assert.equal(step.type, "model_request");
  assert.equal(step.requestId, "r1");
  assert.equal(step.request.system, "system with skill summaries");

  const done = await session.advance({ type: "model_response", requestId: "r1", response: { text: "approved" } });
  assert.deepEqual(done, { type: "done", sessionId: "s", result: { text: "approved", messages: [] } });
  assert.deepEqual(await session.snapshot(), { last: { type: "done", sessionId: "s", result: { text: "approved", messages: [] } } });

  await session.dispose();
  assert.equal(await sandbox.readFile("disposed.txt"), "yes");
});
