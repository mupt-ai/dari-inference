import { runCommand, type RunCommandOptions } from "./run.js";

export async function devCommand(options: RunCommandOptions = {}): Promise<void> {
  console.log("Forge dev currently runs the local agent once. Watch mode will be added after the MVP runtime stabilizes.");
  await runCommand(options);
}
