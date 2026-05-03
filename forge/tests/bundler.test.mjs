import test from "node:test";
import assert from "node:assert/strict";
import { mkdtemp, readFile, writeFile, mkdir } from "node:fs/promises";
import { existsSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { buildForgeProject, loadManifest } from "../packages/sdk/dist/bundler/index.js";

test("loadManifest parses forge.yml with include list", async () => {
  const dir = await mkdtemp(path.join(os.tmpdir(), "forge-manifest-"));
  await writeFile(path.join(dir, "forge.yml"), `name: support-agent\nentrypoint: agent.ts\nruntime: node20\nharness: pi-steppable\ninclude:\n  - AGENTS.md\n  - .pi/extensions/**\n`);
  const manifest = await loadManifest(dir);
  assert.equal(manifest.name, "support-agent");
  assert.equal(manifest.entrypoint, "agent.ts");
  assert.deepEqual(manifest.include, ["AGENTS.md", ".pi/extensions/**"]);
});

test("buildForgeProject creates manifest, bundled agent, and included snapshot files", async () => {
  const dir = await mkdtemp(path.join(os.tmpdir(), "forge-build-"));
  await mkdir(path.join(dir, ".pi/extensions"), { recursive: true });
  await writeFile(path.join(dir, "forge.yml"), `name: build-agent\nentrypoint: agent.ts\nruntime: node20\nharness: pi-steppable\ninclude:\n  - AGENTS.md\n  - .pi/extensions/**\n`);
  await writeFile(path.join(dir, "AGENTS.md"), "public agent instructions");
  await writeFile(path.join(dir, ".pi/extensions/hello.ts"), "export default {};\n");
  await writeFile(path.join(dir, "agent.ts"), `import { defineAgent } from "@mupt-ai/forge";\nexport default defineAgent(async () => "ok");\n`);

  const result = await buildForgeProject({ projectDir: dir });
  const manifest = JSON.parse(await readFile(path.join(result.outDir, "manifest.json"), "utf8"));
  assert.equal(manifest.schemaVersion, 1);
  assert.equal(manifest.name, "build-agent");
  assert.equal(manifest.entrypoint, "agent.mjs");
  assert.ok(existsSync(path.join(result.outDir, "agent.mjs")));
  assert.equal(await readFile(path.join(result.snapshotPath, "AGENTS.md"), "utf8"), "public agent instructions");
  assert.ok(existsSync(path.join(result.snapshotPath, ".pi/extensions/hello.ts")));
});

test("pi-extension example uses a real Pi hello tool extension and snapshots it", async () => {
  const projectDir = path.resolve("examples/pi-extension");
  const extensionText = await readFile(path.join(projectDir, ".pi/extensions/hello.ts"), "utf8");
  assert.match(extensionText, /defineTool/);
  assert.match(extensionText, /pi\.registerTool\(helloTool\)/);
  assert.match(extensionText, /@mariozechner\/pi-coding-agent/);

  const result = await buildForgeProject({ projectDir });
  assert.ok(existsSync(path.join(result.snapshotPath, ".pi/extensions/hello.ts")));
});
