import { writeFile, mkdir } from "node:fs/promises";
import path from "node:path";

export async function initCommand(projectDir = process.cwd()): Promise<void> {
  await mkdir(projectDir, { recursive: true });
  await writeFile(path.join(projectDir, "forge.yml"), `name: ${path.basename(projectDir)}\nentrypoint: agent.ts\nruntime: node20\nharness: pi-steppable\ninclude:\n  - AGENTS.md\n  - CLAUDE.md\n  - .agents/**\n  - .pi/extensions/**\n`);
  await writeFile(path.join(projectDir, "agent.ts"), `import { defineAgent } from "@mupt-ai/forge";\n\nexport default defineAgent(async ({ init, payload }) => {\n  const agent = await init({ model: "anthropic/claude-sonnet-4-6" });\n  const session = await agent.session((payload as { sessionId?: string }).sessionId);\n  return session.prompt((payload as { message?: string }).message ?? "Hello from Forge");\n});\n`);
}
