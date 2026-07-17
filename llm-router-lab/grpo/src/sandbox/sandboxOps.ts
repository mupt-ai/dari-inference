import type { SandboxHandle } from "./runtime.js";
import { withTimeout } from "../utils/concurrency.js";

export async function terminateQuietly(sandbox: SandboxHandle, timeoutMs?: number | undefined): Promise<void> {
  try {
    await withTimeout(sandbox.terminate(), timeoutMs, "Sandbox termination timed out");
  } catch {
    // Best-effort cleanup only.
  }
}

export async function runSandboxTextCommand(
  sandbox: SandboxHandle,
  command: string,
  workdir: string,
  timeoutMs: number | undefined,
): Promise<{ stdout: string; stderr: string; exitCode: number | null }> {
  const process = await sandbox.exec(["bash", "-lc", command], {
    mode: "text",
    workdir,
    ...(timeoutMs === undefined ? {} : { timeoutMs }),
  });
  const [stdout, stderr, exitCode] = await Promise.all([process.stdout.readText(), process.stderr.readText(), process.wait()]);
  return { stdout, stderr, exitCode };
}
