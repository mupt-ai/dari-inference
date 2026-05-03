import test from "node:test";
import assert from "node:assert/strict";
import { mkdtemp } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { LocalSandbox, LocalToolExecutor, builtinToolSchemas } from "../packages/sdk/dist/tools/index.js";

test("builtin tool schemas expose expected coding tools", () => {
  const names = builtinToolSchemas.map((tool) => tool.name).sort();
  assert.deepEqual(names, ["bash", "edit", "find", "grep", "ls", "read", "write"]);
});

test("LocalSandbox and LocalToolExecutor handle file and shell operations", async () => {
  const dir = await mkdtemp(path.join(os.tmpdir(), "forge-tools-"));
  const sandbox = new LocalSandbox(dir);
  const tools = new LocalToolExecutor(sandbox);

  assert.equal(sandbox.cwd, "/workspace");
  assert.equal(sandbox.resolvePath("/workspace/hello.txt"), await import("node:fs").then((fs) => fs.realpathSync(dir)).then((realDir) => path.join(realDir, "hello.txt")));
  assert.equal(await tools.run("write", { path: "hello.txt", content: "hello world" }, "s"), "ok");
  assert.equal(await tools.run("read", { path: "hello.txt" }, "s"), "hello world");
  assert.equal(await tools.run("edit", { path: "hello.txt", oldText: "world", newText: "Forge" }, "s"), "ok");
  assert.equal(await tools.run("read", { path: "hello.txt" }, "s"), "hello Forge");
  const shell = JSON.parse(await tools.run("bash", { command: "printf \"$PWD:forge\"" }, "s"));
  assert.equal(shell.stdout, "/workspace:forge");
  assert.equal(shell.exitCode, 0);
});

test("LocalSandbox rejects path escapes", async () => {
  const dir = await mkdtemp(path.join(os.tmpdir(), "forge-sandbox-"));
  const sandbox = new LocalSandbox(dir);
  assert.throws(() => sandbox.resolvePath("../outside"), /escapes sandbox/);
  assert.throws(() => sandbox.resolvePath("/etc/passwd"), /escapes sandbox/);
});
