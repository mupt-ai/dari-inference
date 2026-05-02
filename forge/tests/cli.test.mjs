import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { mkdtemp, readFile } from "node:fs/promises";
import { existsSync } from "node:fs";
import os from "node:os";
import path from "node:path";

const cli = path.resolve("packages/cli/dist/index.js");

test("forge init and forge build work from the CLI", async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), "forge-cli-"));
  const project = path.join(root, "my-agent");
  await run([cli, "init", project]);
  assert.ok(existsSync(path.join(project, "forge.yml")));
  assert.ok(existsSync(path.join(project, "agent.ts")));
  await run([cli, "build", "--cwd", project]);
  assert.ok(existsSync(path.join(project, ".forge/build/manifest.json")));
  const manifest = JSON.parse(await readFile(path.join(project, ".forge/build/manifest.json"), "utf8"));
  assert.equal(manifest.name, "my-agent");
});

test("forge deploy posts a built bundle to a backend URL", async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), "forge-deploy-"));
  const project = path.join(root, "agent");
  await run([cli, "init", project]);

  let body = "";
  const server = createServer((req, res) => {
    assert.equal(req.method, "POST");
    assert.equal(req.url, "/v1/forge/agents");
    req.on("data", (chunk) => { body += chunk; });
    req.on("end", () => {
      res.setHeader("content-type", "application/json");
      res.end(JSON.stringify({ agent_id: "agent_123", endpoint: "https://example.test/agent_123" }));
    });
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  try {
    const result = await run([cli, "deploy", "--cwd", project, "--target", "managed", "--url", `http://127.0.0.1:${port}`]);
    assert.match(result.stdout, /agent_123/);
    const payload = JSON.parse(body);
    assert.equal(payload.target, "managed");
    assert.equal(payload.manifest.name, "agent");
    assert.equal(typeof payload.agent, "string");
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
});

function run(args) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, args, { cwd: path.resolve("."), env: process.env });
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
