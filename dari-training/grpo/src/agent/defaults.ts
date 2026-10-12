export const DEFAULT_AGENT_INSTRUCTIONS = [
  "You are a careful coding agent running in an isolated sandbox.",
  "Work in the configured repository directory.",
  "Make only the changes needed to satisfy the user's request.",
  "Use shell and file tools when useful, and run targeted validation when practical.",
].join("\n");

// A project instructions file (AGENTS.md and the like) as pi loads it.
export interface ContextFile {
  path: string;
  content: string;
}

/** The agent's system prompt with project context appended the way pi renders it. */
export function agentInstructions(contextFiles: readonly ContextFile[]): string {
  if (contextFiles.length === 0) return DEFAULT_AGENT_INSTRUCTIONS;
  return [
    DEFAULT_AGENT_INSTRUCTIONS,
    "Project-specific instructions and guidelines:",
    ...contextFiles.map(
      ({ path, content }) => `<project_instructions path="${path}">\n${content}\n</project_instructions>`,
    ),
  ].join("\n\n");
}

export const DEFAULT_AGENT_THINKING_LEVEL = "xhigh";
export const DEFAULT_SANDBOX_THINKING_LEVEL = DEFAULT_AGENT_THINKING_LEVEL;
export const DEFAULT_MODEL_CALL_RETRY_ATTEMPTS = 3;
export const DEFAULT_MODEL_CALL_RETRY_INITIAL_BACKOFF_MS = 1_000;
// This is persisted inside resumable sandbox snapshots; keep the stable runtime path.
export const NODE_STATE_DIR = "/router-lab";
export const NODE_STATE_PATH = `${NODE_STATE_DIR}/node_state.json`;
export const DEFAULT_FORK_SANDBOX_CONCURRENCY = 8;
export const DEFAULT_FORK_TASK_SANDBOX_CONCURRENCY = 1;
export const MAX_FORK_SANDBOX_CONCURRENCY = 100;
export const DEFAULT_FORK_SAMPLE_PCT = 100;
export const DEFAULT_ARTIFACT_PREFIX = "sandbox";
