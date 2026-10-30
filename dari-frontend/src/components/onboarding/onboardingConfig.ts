export const DOCS_QUICKSTART_URL =
  "https://docs.dari.dev/router/quickstart";
export const KEY_PLACEHOLDER = "<ROUTING_API_KEY>";

export const DARI_CLI_INSTALL_COMMAND =
  "curl -fsSL https://raw.githubusercontent.com/mupt-ai/dari-cli/main/install.sh | bash";
export type OnboardingPath = "agents" | "api";

export function onboardingSteps(path: OnboardingPath) {
  return [
    { key: "welcome", label: "Choose Your Setup" },
    ...(path === "agents"
      ? [{ key: "agents", label: "Coding Agents" }]
      : [{ key: "key", label: "Routing Key" }, { key: "request", label: "First Request" }]),
    { key: "next", label: "Next Steps" },
  ];
}

export const SNIPPET_LANGUAGES = [
  { value: "curl", label: "cURL" },
  { value: "python", label: "Python" },
  { value: "javascript", label: "JavaScript" },
] as const;

export type SnippetLanguage = (typeof SNIPPET_LANGUAGES)[number]["value"];

export const AGENT_TOOLS = [
  { value: "claude-code", label: "Claude Code" },
  { value: "codex", label: "Codex" },
  { value: "pi", label: "Pi" },
  { value: "claude-app", label: "Claude App" },
  { value: "codex-app", label: "Codex App" },
] as const;

export type AgentTool = (typeof AGENT_TOOLS)[number]["value"];

export function buildSnippet(
  language: SnippetLanguage,
  endpointBase: string,
  apiKey: string | null
): string {
  const key = apiKey ?? KEY_PLACEHOLDER;
  switch (language) {
    case "curl":
      return `curl -X POST "${endpointBase}/chat/completions" \\
  -H "Authorization: Bearer ${key}" \\
  -H "Content-Type: application/json" \\
  -d '{
    "model": "dari/routing",
    "messages": [
      {"role": "user", "content": "Hello from Dari"}
    ]
  }'`;
    case "python":
      return `from openai import OpenAI

client = OpenAI(
    base_url="${endpointBase}",
    api_key="${key}",
)

response = client.chat.completions.create(
    model="dari/routing",
    messages=[{"role": "user", "content": "Hello from Dari"}],
)
print(response.choices[0].message.content)`;
    case "javascript":
      return `import OpenAI from "openai";

const client = new OpenAI({
  baseURL: "${endpointBase}",
  apiKey: "${key}",
});

const response = await client.chat.completions.create({
  model: "dari/routing",
  messages: [{ role: "user", content: "Hello from Dari" }],
});
console.log(response.choices[0].message.content);`;
  }
}

const AGENT_COMMANDS: Record<AgentTool, string> = {
  "claude-code": "dari claude",
  codex: "dari codex",
  pi: "dari pi",
  // Desktop apps never run through the launcher; setup writes their config.
  "claude-app": "dari claude --setup",
  "codex-app": "dari codex --setup",
};

export function buildAgentSnippet(tool: AgentTool): string {
  return `${DARI_CLI_INSTALL_COMMAND}\n${AGENT_COMMANDS[tool]}`;
}
