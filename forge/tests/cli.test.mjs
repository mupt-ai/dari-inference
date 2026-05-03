import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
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
