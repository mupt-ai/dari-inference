import { rm } from "node:fs/promises";
import { isAbsolute } from "node:path";
import { runCommand } from "../../utils/process.js";
import { optionalRowString, requiredRowString, type SwebenchTaskRow } from "./swebench_rows.js";

const GIT_PREPARE_MAX_ATTEMPTS = 3;
const GIT_PREPARE_INITIAL_BACKOFF_MS = 1_000;

export async function cloneSwebenchRepo(row: SwebenchTaskRow, repoDir: string, baseCommit: string): Promise<void> {
  const repoUrl = repoUrlForTask(row);
  const usePartialClone = !isLocalRepoUrl(repoUrl);
  try {
    await cloneRepoOnce({ repoUrl, repoDir, baseCommit, usePartialClone });
  } catch (error) {
    if (!usePartialClone || !isPromisorRemoteFailure(error)) throw error;
    await rm(repoDir, { recursive: true, force: true });
    await cloneRepoOnce({ repoUrl, repoDir, baseCommit, usePartialClone: false });
  }
}

async function cloneRepoOnce(options: { repoUrl: string; repoDir: string; baseCommit: string; usePartialClone: boolean }): Promise<void> {
  const { repoUrl, repoDir, baseCommit, usePartialClone } = options;
  const cloneArgs = ["clone", "--no-checkout", repoUrl, repoDir];
  if (usePartialClone) cloneArgs.splice(1, 0, "--filter=blob:none");
  await runGitPrepareCommand(cloneArgs, {
    timeoutMs: 900_000,
    beforeRetry: async () => rm(repoDir, { recursive: true, force: true }),
  });
  await runGitPrepareCommand(["-C", repoDir, "checkout", "--force", baseCommit], { timeoutMs: 300_000 });
  await runGitPrepareCommand(["-C", repoDir, "clean", "-fdx"], { timeoutMs: 300_000, maxAttempts: 1 });
}

async function runGitPrepareCommand(
  args: string[],
  options: { timeoutMs: number; maxAttempts?: number | undefined; beforeRetry?: (() => Promise<void>) | undefined },
): Promise<void> {
  const maxAttempts = options.maxAttempts ?? GIT_PREPARE_MAX_ATTEMPTS;
  let lastError: unknown;
  for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
    try {
      await runCommand("git", args, { timeoutMs: options.timeoutMs });
      return;
    } catch (error) {
      lastError = error;
      if (attempt >= maxAttempts || !isRetryableGitPrepareFailure(error)) break;
      await options.beforeRetry?.();
      await sleep(GIT_PREPARE_INITIAL_BACKOFF_MS * attempt);
    }
  }
  throw lastError;
}

export function isRetryableGitPrepareFailure(error: unknown): boolean {
  const message = errorMessage(error);
  return /Operation timed out|Connection timed out|Recv failure|Failed to connect|Could not resolve host/i.test(message)
    || /remote end hung up unexpectedly|early EOF|RPC failed|HTTP\/2 stream|TLS connection/i.test(message)
    || /could not fetch [0-9a-f]+ from promisor remote/i.test(message);
}

function isPromisorRemoteFailure(error: unknown): boolean {
  return /promisor remote/i.test(errorMessage(error));
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function repoUrlForTask(row: SwebenchTaskRow): string {
  const repoUrl = optionalRowString(row, "repo_url");
  if (repoUrl) return repoUrl;
  const repo = requiredRowString(row, "repo");
  return `https://github.com/${repo}.git`;
}

function isLocalRepoUrl(repoUrl: string): boolean {
  if (repoUrl.startsWith("file:")) return true;
  if (/^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(repoUrl)) return false;
  return isAbsolute(repoUrl) || repoUrl.startsWith(".") || repoUrl.startsWith("~");
}

async function sleep(ms: number): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, ms));
}
