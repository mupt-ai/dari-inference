export const DOCS_QUICKSTART_URL =
  "https://docs.dari.dev/router/quickstart";

export const DARI_CLI_INSTALL_COMMAND =
  "curl -fsSL https://raw.githubusercontent.com/mupt-ai/dari/main/install.sh | bash";

export const AGENT_TOOLS = [
  { value: "claude-code", label: "Claude Code" },
  { value: "codex", label: "Codex" },
  { value: "opencode", label: "OpenCode" },
  { value: "pi", label: "Pi" },
  { value: "claude-app", label: "Claude App" },
  { value: "codex-app", label: "Codex App" },
] as const;

export type AgentTool = (typeof AGENT_TOOLS)[number]["value"];

const AGENT_COMMANDS: Record<AgentTool, string> = {
  "claude-code": "dari claude",
  codex: "dari codex",
  opencode: "dari opencode",
  pi: "dari pi",
  // Desktop apps never run through the launcher; setup writes their config.
  "claude-app": "dari claude --setup-desktop",
  "codex-app": "dari codex --setup-desktop",
};

export function buildAgentSnippet(tool: AgentTool): string {
  return `${DARI_CLI_INSTALL_COMMAND}\n${AGENT_COMMANDS[tool]}`;
}
