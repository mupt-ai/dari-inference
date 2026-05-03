import { buildForgeProject } from "@mupt-ai/forge/bundler";

export async function buildCommand(projectDir = process.cwd()): Promise<void> {
  const result = await buildForgeProject({ projectDir });
  console.log(`Built Forge agent: ${result.outDir}`);
  console.log(`  manifest: ${result.outDir}/manifest.json`);
  console.log(`  agent:    ${result.agentPath}`);
  console.log(`  snapshot: ${result.snapshotPath}`);
}
