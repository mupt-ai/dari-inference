import { readFile } from "node:fs/promises";
import path from "node:path";
import { buildForgeProject } from "@mupt-ai/forge-bundler";

export type DeployOptions = { projectDir?: string; target?: string; url?: string; token?: string };

export async function deployCommand(options: DeployOptions = {}): Promise<void> {
  const target = options.target ?? "managed";
  if (target !== "managed" && target !== "self-hosted") throw new Error(`Unsupported deploy target: ${target}`);
  const apiUrl = options.url ?? process.env.FORGE_API_URL;
  if (!apiUrl) throw new Error("Set FORGE_API_URL or pass --url for deploy.");
  const token = options.token ?? process.env.FORGE_TOKEN;
  const build = await buildForgeProject({ projectDir: options.projectDir });
  const [manifest, agent] = await Promise.all([
    readFile(path.join(build.outDir, "manifest.json"), "utf8"),
    readFile(build.agentPath, "utf8"),
  ]);
  const response = await fetch(new URL("/v1/forge/agents", apiUrl), {
    method: "POST",
    headers: { "content-type": "application/json", ...(token ? { authorization: `Bearer ${token}` } : {}) },
    body: JSON.stringify({ target, manifest: JSON.parse(manifest), agent }),
  });
  if (!response.ok) throw new Error(`Deploy failed (${response.status}): ${await response.text()}`);
  console.log(JSON.stringify(await response.json(), null, 2));
}
