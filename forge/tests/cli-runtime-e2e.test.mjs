import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { cp, mkdtemp, readFile, symlink } from "node:fs/promises";
import { existsSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

const cli = path.resolve("packages/cli/dist/index.js");

test("forge run imports an example agent and drives the sandbox runtime over HTTP", async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), "forge-cli-runtime-e2e-"));
  const project = path.join(root, "http-runtime-agent");
  await cp(path.resolve("tests/fixtures/http-runtime-agent"), project, { recursive: true });

  const workspaceNodeModules = path.resolve("node_modules");
  if (existsSync(workspaceNodeModules)) {
    await symlink(workspaceNodeModules, path.join(project, "node_modules"), "dir");
  }

  const runtimePackage = pathToFileURL(path.resolve("tests/fixtures/fake-steppable-runtime/index.js")).href;
  const result = await run([cli, "run", "--cwd", project, "--message", "hello over http", "--session", "s-http"], {
    FORGE_RUNTIME_PACKAGE: runtimePackage,
  });

  const output = JSON.parse(result.stdout);
  assert.equal(output.type, "model_request");
  assert.equal(output.sessionId, "s-http");
  assert.equal(output.requestId, "r1");
  assert.equal(output.request.system, "HTTP runtime e2e instructions");
  assert.deepEqual(output.request.messages, [{ role: "user", content: "hello over http" }]);

  const inside = JSON.parse(await readFile(path.join(project, "inside-runtime.txt"), "utf8"));
  assert.equal(inside.options.sessionId, "s-http");
  assert.equal(inside.options.cwd, "/workspace");
  assert.equal(await readFile(path.join(project, "disposed.txt"), "utf8"), "yes");
});

function run(args, env = {}) {
  return new Promise((resolve, reject) => {
    const child = spawnNode(args, env);
    let stdout = "";
    let stderr = "";
    child.stdout.on("data", (chunk) => { stdout += chunk; });
    child.stderr.on("data", (chunk) => { stderr += chunk; });
    child.on("close", (code) => {
      if (code === 0) resolve({ stdout, stderr });
      else reject(new Error(`Command failed (${code}): ${process.execPath} ${args.join(" ")}\nSTDOUT:\n${stdout}\nSTDERR:\n${stderr}`));
    });
  });
}

function spawnNode(args, env) {
  return spawn(process.execPath, args, { cwd: path.resolve("."), env: { ...process.env, ...env } });
}
