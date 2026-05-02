import path from "node:path";
import { buildForgeProject } from "@mupt-ai/forge-bundler";
import { invokeAgent } from "@mupt-ai/forge-runtime";
import { LocalRunner } from "@mupt-ai/forge-runners";

export type RunCommandOptions = { projectDir?: string; message?: string; sessionId?: string };

export async function runCommand(options: RunCommandOptions = {}): Promise<void> {
  const projectDir = path.resolve(options.projectDir ?? process.cwd());
  const build = await buildForgeProject({ projectDir });
  const result = await invokeAgent(
    { entrypoint: build.agentPath, runner: new LocalRunner({ cwd: projectDir }) },
    { payload: { message: options.message ?? "Hello from Forge", sessionId: options.sessionId } },
  );
  console.log(typeof result === "string" ? result : JSON.stringify(result, null, 2));
}
