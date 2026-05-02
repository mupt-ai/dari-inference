import { mkdir, rm, writeFile } from "node:fs/promises";
import path from "node:path";
import { build as esbuild } from "esbuild";
import { createSnapshot } from "./snapshot.js";
import { loadManifest, toBuildManifest, type BuildManifest, type ForgeManifest } from "./manifest.js";

export type ForgeBuildOptions = {
  projectDir?: string;
  outDir?: string;
};

export type ForgeBuildResult = {
  projectDir: string;
  outDir: string;
  manifest: ForgeManifest;
  buildManifest: BuildManifest;
  agentPath: string;
  snapshotPath: string;
};

export async function buildForgeProject(options: ForgeBuildOptions = {}): Promise<ForgeBuildResult> {
  const projectDir = path.resolve(options.projectDir ?? process.cwd());
  const outDir = path.resolve(projectDir, options.outDir ?? ".forge/build");
  const manifest = await loadManifest(projectDir);
  const buildManifest = toBuildManifest(manifest);

  await rm(outDir, { recursive: true, force: true });
  await mkdir(outDir, { recursive: true });

  const entry = path.resolve(projectDir, manifest.entrypoint);
  const agentPath = path.join(outDir, "agent.mjs");

  await esbuild({
    entryPoints: [entry],
    outfile: agentPath,
    bundle: true,
    platform: "node",
    format: "esm",
    target: "node20",
    sourcemap: true,
    packages: "external",
    external: ["@mupt-ai/forge", "@mupt-ai/pi-coding-agent"],
  });

  const snapshotPath = await createSnapshot(projectDir, manifest.include, outDir);
  await writeFile(path.join(outDir, "manifest.json"), `${JSON.stringify(buildManifest, null, 2)}\n`);

  return { projectDir, outDir, manifest, buildManifest, agentPath, snapshotPath };
}
