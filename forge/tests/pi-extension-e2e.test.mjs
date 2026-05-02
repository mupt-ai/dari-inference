import test from "node:test";
import assert from "node:assert/strict";
import { cp, mkdir, mkdtemp, symlink } from "node:fs/promises";
import { existsSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

const defaultPiPath = "/opt/homebrew/lib/node_modules/@mariozechner/pi-coding-agent";
const piPackagePath = process.env.PI_CODING_AGENT_PATH ?? (existsSync(defaultPiPath) ? defaultPiPath : undefined);

test("pi-extension example loads and executes the real Pi hello extension", { skip: piPackagePath ? false : "Set PI_CODING_AGENT_PATH to run real Pi extension e2e" }, async () => {
  const projectDir = await mkdtemp(path.join(os.tmpdir(), "forge-pi-extension-e2e-"));
  const agentDir = await mkdtemp(path.join(os.tmpdir(), "forge-pi-agent-"));
  await mkdir(path.join(projectDir, ".pi/extensions"), { recursive: true });
  await cp(path.resolve("examples/pi-extension/.pi/extensions/hello.ts"), path.join(projectDir, ".pi/extensions/hello.ts"));

  // The real example extension imports Pi packages by package name. In this
  // standalone repo test, point module resolution at a local/global Pi checkout.
  const globalRoot = path.dirname(path.dirname(piPackagePath));
  await mkdir(path.join(projectDir, "node_modules/@mariozechner"), { recursive: true });
  for (const packageName of ["pi-coding-agent", "pi-ai", "pi-agent-core", "pi-tui"]) {
    const target = path.join(globalRoot, "@mariozechner", packageName);
    if (existsSync(target)) await symlink(target, path.join(projectDir, "node_modules/@mariozechner", packageName));
  }
  const typebox = path.join(globalRoot, "typebox");
  if (existsSync(typebox)) await symlink(typebox, path.join(projectDir, "node_modules/typebox"));

  const pi = await import(pathToFileURL(path.join(piPackagePath, "dist/index.js")).href);
  const { session } = await pi.createAgentSession({ cwd: projectDir, agentDir, noTools: "builtin" });
  try {
    const tools = session.getAllTools();
    const helloInfo = tools.find((tool) => tool.name === "hello");
    assert.ok(helloInfo, `Loaded tools: ${tools.map((tool) => tool.name).join(", ")}`);
    assert.equal(helloInfo.sourceInfo.source, "auto");
    assert.match(helloInfo.sourceInfo.path, /\.pi\/extensions\/hello\.ts$/);

    const helloTool = session.getToolDefinition("hello");
    assert.ok(helloTool);
    const result = await helloTool.execute("call-1", { name: "Forge" }, undefined, undefined, session.createReplacedSessionContext());
    assert.deepEqual(result, {
      content: [{ type: "text", text: "Hello, Forge!" }],
      details: { greeted: "Forge" },
    });
  } finally {
    session.dispose();
  }
});
