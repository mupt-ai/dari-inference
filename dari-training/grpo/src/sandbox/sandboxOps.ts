import type { SandboxHandle } from "./runtime.js";
import { withTimeout } from "../utils/concurrency.js";

export async function terminateQuietly(sandbox: SandboxHandle, timeoutMs?: number | undefined): Promise<void> {
  try {
    await withTimeout(sandbox.terminate(), timeoutMs, "Sandbox termination timed out");
  } catch {
    // Best-effort cleanup only.
  }
}

/**
 * Runs each start command to completion. Output goes to a file, not the exec
 * stream: a command that starts a service leaves it holding its output, and a
 * held stream would never end.
 */
export async function runStartCommands(
  sandbox: SandboxHandle,
  commands: readonly string[] | undefined,
  workdir: string,
  timeoutMs: number | undefined,
): Promise<void> {
  for (const command of commands ?? []) {
    const result = await withTimeout(
      runSandboxTextCommand(
        sandbox,
        `(${command}) >/tmp/dari-start.log 2>&1; code=$?; tail -c 2000 /tmp/dari-start.log; exit $code`,
        workdir,
        timeoutMs,
      ),
      timeoutMs,
      `Sandbox start command timed out: ${command}`,
    );
    if (result.exitCode !== 0) {
      throw new Error(`Sandbox start command exited ${result.exitCode}: ${command}\n${result.stdout}${result.stderr}`);
    }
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
