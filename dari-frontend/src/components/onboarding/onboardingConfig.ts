import { ROUTING_URL } from "@/lib/env";

export const DOCS_QUICKSTART_URL =
  "https://docs.dari.dev/router/quickstart";
export const KEY_PLACEHOLDER = "<ROUTING_API_KEY>";

export const STEPS = [
  { key: "welcome", label: "Welcome" },
  { key: "key", label: "Routing Key" },
  { key: "request", label: "First Request" },
  { key: "agents", label: "Coding Agents" },
  { key: "next", label: "Next Steps" },
] as const;

export type OnboardingStep = (typeof STEPS)[number]["key"];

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
] as const;

export type AgentTool = (typeof AGENT_TOOLS)[number]["value"];

export function routingEndpointBase(): string {
  return ROUTING_URL ? `${ROUTING_URL}/v1` : "";
}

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

export function buildAgentSnippet(
  tool: AgentTool,
  routingOrigin: string,
  apiKey: string | null
): string {
  const key = apiKey ?? "dari_...";
  switch (tool) {
    case "claude-code":
      return `export DARI_ROUTING_API_KEY="${key}"

ANTHROPIC_BASE_URL="${routingOrigin}" \\
ANTHROPIC_AUTH_TOKEN="$DARI_ROUTING_API_KEY" \\
ANTHROPIC_API_KEY="" \\
CLAUDE_CODE_EFFORT_LEVEL="auto" \\
claude --model dari/routing`;
    case "codex":
      return `export DARI_ROUTING_API_KEY="${key}"

mkdir -p ~/.codex
cat > ~/.codex/dari.config.toml <<'EOF'
model = "dari/routing"
model_provider = "dari"
model_reasoning_summary = "none"

[model_providers.dari]
name = "Dari"
base_url = "${routingOrigin}/v1"
env_key = "DARI_ROUTING_API_KEY"
wire_api = "responses"
EOF

codex --profile dari`;
    case "pi":
      return `export DARI_ROUTING_API_KEY="${key}"

# Writes ~/.pi/agent/models.json only if it doesn't exist; if it does,
# merge the "dari" provider below into it manually.
mkdir -p ~/.pi/agent
[ -f ~/.pi/agent/models.json ] && echo "models.json exists — merge manually" || cat > ~/.pi/agent/models.json <<'EOF'
{
  "providers": {
    "dari": {
      "baseUrl": "${routingOrigin}/v1",
      "api": "openai-completions",
      "apiKey": "$DARI_ROUTING_API_KEY",
      "models": [
        {"id": "dari/routing", "name": "Dari Router", "reasoning": false}
      ]
    }
  }
}
EOF

pi --provider dari --model dari/routing`;
  }
}
