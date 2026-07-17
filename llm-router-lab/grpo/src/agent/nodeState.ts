import type { AgentMessage } from "@earendil-works/pi-agent-core";
import { NODE_STATE_DIR, NODE_STATE_PATH } from "./defaults.js";
import type { SandboxHandle } from "../sandbox/runtime.js";
import type { SandboxNodeState } from "./types.js";
import type { TaskRef } from "../types.js";
import { nowIso } from "../utils/time.js";
import { TimeoutError, withTimeout } from "../utils/concurrency.js";
import { isRetryableSandboxInfrastructureError } from "../sandbox/infraRetry.js";

export { NODE_STATE_PATH } from "./defaults.js";

export const DEFAULT_NODE_STATE_FILESYSTEM_READ_TIMEOUT_MS = 30_000;
export const DEFAULT_NODE_STATE_EXEC_FALLBACK_TIMEOUT_MS = 60_000;

export interface ReadStateOptions {
  totalTimeoutMs?: number | undefined;
  filesystemReadTimeoutMs?: number | undefined;
  fallbackCommandTimeoutMs?: number | undefined;
}

export async function readState(sandbox: SandboxHandle, options: ReadStateOptions = {}): Promise<SandboxNodeState> {
  return JSON.parse(await readStateText(sandbox, options)) as SandboxNodeState;
}

export async function writeState(sandbox: SandboxHandle, state: SandboxNodeState): Promise<void> {
  await sandbox.filesystem.makeDirectory(NODE_STATE_DIR, { createParents: true });
  await sandbox.filesystem.writeText(`${JSON.stringify(state, null, 2)}\n`, NODE_STATE_PATH);
}

export function createRootNodeState(options: { task: TaskRef; message: string; instructions: string }): SandboxNodeState {
  return {
    schemaVersion: 1,
    kind: "sandbox_node_state",
    task: options.task,
    depth: 0,
    messages: [userMessage(options.message)],
    createdAt: nowIso(),
    instructions: options.instructions,
  };
}

export function createNextNodeState(options: {
  previous: SandboxNodeState;
  messages: AgentMessage[];
  depth: number;
}): SandboxNodeState {
  return {
    schemaVersion: 1,
    kind: "sandbox_node_state",
    task: options.previous.task,
    depth: options.depth,
    messages: options.messages,
    createdAt: nowIso(),
    instructions: options.previous.instructions,
  };
}

export function prepareNodeStateForContinuation(state: SandboxNodeState): SandboxNodeState {
  const lastMessage = state.messages.at(-1);
  if (
    lastMessage?.role !== "assistant" ||
    (lastMessage.stopReason !== "error" && lastMessage.stopReason !== "aborted")
  ) {
    return state;
  }
  return {
    ...state,
    messages: state.messages.slice(0, -1),
  };
}

export function userMessage(text: string): AgentMessage {
  return { role: "user", content: [{ type: "text", text }], timestamp: Date.now() };
}

interface ReadStateBudget {
  deadlineMs: number;
  timeoutMs: number;
}

async function readStateText(sandbox: SandboxHandle, options: ReadStateOptions): Promise<string> {
  const budget = createReadStateBudget(options.totalTimeoutMs);
  const filesystemRead = sandbox.filesystem.readText(NODE_STATE_PATH);
  filesystemRead.catch(() => undefined);
  try {
    return await withTimeout(
      filesystemRead,
      phaseTimeoutMs(options.filesystemReadTimeoutMs ?? DEFAULT_NODE_STATE_FILESYSTEM_READ_TIMEOUT_MS, budget),
      `Sandbox node state filesystem read timed out for ${NODE_STATE_PATH}`,
      { path: NODE_STATE_PATH },
    );
  } catch (error) {
    if (!(error instanceof TimeoutError) && !isRetryableSandboxInfrastructureError(error)) throw error;
    return await readStateTextViaExec(sandbox, options, budget);
  }
}

async function readStateTextViaExec(sandbox: SandboxHandle, options: ReadStateOptions, budget: ReadStateBudget | undefined): Promise<string> {
  const timeoutMs = phaseTimeoutMs(options.fallbackCommandTimeoutMs ?? DEFAULT_NODE_STATE_EXEC_FALLBACK_TIMEOUT_MS, budget);
  return await withTimeout(
    readStateTextViaExecWithTimeout(sandbox, timeoutMs),
    timeoutMs,
    `Sandbox node state fallback command timed out for ${NODE_STATE_PATH}`,
    { path: NODE_STATE_PATH },
  );
}

async function readStateTextViaExecWithTimeout(sandbox: SandboxHandle, timeoutMs: number | undefined): Promise<string> {
  const process = await sandbox.exec(["bash", "-lc", 'cat -- "$ROUTER_LAB_NODE_STATE_PATH"'], {
    mode: "text",
    timeoutMs,
    env: { ROUTER_LAB_NODE_STATE_PATH: NODE_STATE_PATH },
  });
  const [stdout, stderr, exitCode] = await Promise.all([process.stdout.readText(), process.stderr.readText(), process.wait()]);
  if (exitCode !== 0) {
    const stderrSummary = stderr.trim();
    throw new Error(
      `Sandbox node state fallback command exited with code ${exitCode}${stderrSummary.length === 0 ? "" : `: ${stderrSummary}`}`,
    );
  }
  return stdout;
}

function createReadStateBudget(timeoutMs: number | undefined): ReadStateBudget | undefined {
  if (timeoutMs === undefined || timeoutMs <= 0) return undefined;
  if (!Number.isFinite(timeoutMs)) throw new Error("readState totalTimeoutMs must be finite when provided");
  return { deadlineMs: Date.now() + timeoutMs, timeoutMs };
}

function phaseTimeoutMs(preferredTimeoutMs: number, budget: ReadStateBudget | undefined): number | undefined {
  if (budget === undefined) return preferredTimeoutMs;
  const remainingMs = budget.deadlineMs - Date.now();
  if (remainingMs <= 0) {
    throw new TimeoutError(`Sandbox node state read budget exhausted for ${NODE_STATE_PATH} after ${budget.timeoutMs}ms`, budget.timeoutMs, {
      path: NODE_STATE_PATH,
    });
  }
  return Math.min(preferredTimeoutMs, remainingMs);
}
