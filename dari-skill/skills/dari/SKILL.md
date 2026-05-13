---
name: dari
description: Use when the user wants to create, deploy, publish, or run a Dari agent; work with dari.yml; use the Dari CLI/API; create sessions; configure webhooks; add tools/functions; manage credentials, storage, skills, extensions, or CI publishing. Triggers on "dari.yml", "dari deploy", "dari init", "Dari agent", "agent session", "webhook", "custom tool", "external tool", "function", or "hosted agent API".
---

# Dari

Dari turns an agent project into a hosted API with durable sessions, sandboxed execution, and replayable history. Always prefer the docs when a field, flag, or endpoint is not covered here: https://docs.dari.dev. LLM-readable docs are available at https://docs.dari.dev/llms.txt and https://docs.dari.dev/llms-full.txt.

Use this as a quick guide. Run safe, non-secret commands for the user. For credentials or API keys, ask the user to paste values themselves or use `--value-stdin` from their own shell.

## Install and authenticate

```bash
curl -fsSL https://raw.githubusercontent.com/mupt-ai/dari-cli/main/install.sh | bash
dari --version
dari update --check
dari auth login
dari auth status
```

Homebrew is also supported: `brew install mupt-ai/tap/dari`. Without either installer, download a release from https://github.com/mupt-ai/dari-cli/releases.

For scripts or CI, create an org API key from a logged-in shell and store it as `DARI_API_KEY`:

```bash
dari api-keys create --name ci
export DARI_API_KEY=dari_...
```

Useful org commands:

```bash
dari org list
dari org create <name>
dari org switch <slug-or-id>
dari org members
dari org invite <email> --role member
```

## Create an agent

Scaffold a project:

```bash
dari init my-agent
cd my-agent
```

Common init flags:

```bash
dari init my-agent --name my-agent
dari init my-agent --skill review
dari init recursive-agent --recursive
```

A minimal hand-written project is:

```text
my-agent/
  dari.yml
  prompts/system.md
```

```yaml
# dari.yml
name: my-agent
harness: pi
instructions:
  system: prompts/system.md
llm:
  model: openai/gpt-5.5
```

```markdown
<!-- prompts/system.md -->
You are a helpful agent. Follow the user's instructions.
```

Deploy it:

```bash
dari deploy .
dari deploy . --dry-run
dari agent list
dari agent delete <agent_id> --yes
```

`dari deploy` returns an `agent_id` such as `agt_123`. Deploying again publishes a new version for the same agent name. To force publishing to an existing agent, use:

```bash
dari deploy . --agent-id <agent_id-or-name>
```

## Runtime credentials and BYOK

Most agents do not need stored credentials. Only add provider credential fields when the user is bringing their own keys:

- `llm.api_key_secret` belongs only when using a BYOK LLM provider key, usually with `llm.base_url`.
- `sandbox.provider_api_key_secret` belongs only when using a BYOK E2B key.

Do not add placeholder `OPENROUTER_API_KEY` or `E2B_API_KEY` requirements by default. If the user does need BYOK, store the key as an org credential and reference the credential name in `dari.yml`:

```bash
dari credentials list
dari credentials add OPENROUTER_API_KEY
dari credentials add E2B_API_KEY
dari credentials remove OPENROUTER_API_KEY
```

```yaml
llm:
  model: anthropic/claude-sonnet-4.6
  base_url: https://openrouter.ai/api/v1
  api_key_secret: OPENROUTER_API_KEY

sandbox:
  provider: e2b
  provider_api_key_secret: E2B_API_KEY
```

Use `sandbox.secrets` only for app-specific runtime secrets that sandbox code needs, not for E2B or LLM provider keys:

```bash
dari credentials add INTERNAL_API_TOKEN --value-stdin < token.txt
```

```yaml
sandbox:
  secrets:
    - INTERNAL_API_TOKEN
```

Credential and secret names must be env-var safe: `^[A-Z_][A-Z0-9_]*$`.

## Configure the sandbox

The `sandbox` block is optional for defaults. Add it when the agent needs packages, runtimes, setup, resources, internet access, storage, or a Dockerfile.

```yaml
sandbox:
  provider: e2b
  internet_access: false
  runtimes:
    node: "20"
    python: "3.13"
  packages:
    apt:
      - ripgrep
  setup:
    script: scripts/setup.sh
  resources:
    cpu: 4
    memory_mb: 8192
```

Use a Dockerfile only when the user needs full image control:

```yaml
sandbox:
  provider: e2b
  dockerfile: Dockerfile
```

Do not combine `sandbox.dockerfile` with `sandbox.runtimes`, `sandbox.packages`, or `sandbox.setup`.

## Built-in tools

If `built_in_tools` is omitted, Dari gives the agent `read`, `bash`, `edit`, and `write`. To choose explicitly:

```yaml
built_in_tools:
  - read
  - bash
  - edit
  - write
  - grep
  - find
  - ls
```

Valid built-ins are only: `read`, `bash`, `edit`, `write`, `grep`, `find`, `ls`. These names are reserved and cannot be used for custom tools.

## Add functions / custom tools

Dari exposes custom tools to the model as typed functions. There are two kinds:

- `kind: main` — Dari runs the handler in the session sandbox.
- `kind: external` — the user's app runs the function and submits the result back to Dari.

### Dari-executed function

Prefer code-first TypeScript tools when possible. Put the tool entrypoint at `tools/<name>/tool.ts`. `dari deploy` infers the tool name from the folder and adds a custom-tool entry to the uploaded manifest. Keep the schema in the exported `inputSchema`; do not inline `input_schema_json` or `output_schema_json` into `dari.yml`.

```ts
// tools/repo_search/tool.ts
export const description = "Search the repository for matching content.";

export const inputSchema = {
  type: "object",
  properties: {
    query: { type: "string", minLength: 1 },
  },
  required: ["query"],
  additionalProperties: false,
};

export async function handler(input: { query: string }) {
  return { matches: [] };
}
```

For Python tools, use a tool directory with a `tool.yml` schema reference:

```yaml
# dari.yml
custom_tools:
  - name: summarize_file
    path: tools/summarize_file
    kind: main
```

```yaml
# tools/summarize_file/tool.yml
name: summarize_file
description: Summarize one file.
input_schema: input.schema.json
runtime: python
handler: handler.py:main
```

```json
// tools/summarize_file/input.schema.json
{
  "type": "object",
  "properties": {
    "path": { "type": "string" }
  },
  "required": ["path"]
}
```

```python
# tools/summarize_file/handler.py
def main(input):
    return {"summary": "..."}
```

### External function

Use external functions when the function must run in the user's infrastructure.

```yaml
# dari.yml
custom_tools:
  - name: lookup_ticket
    path: tools/lookup_ticket
    kind: external
    timeout_seconds: 60
```

```yaml
# tools/lookup_ticket/tool.yml
name: lookup_ticket
description: Look up a support ticket by ID.
input_schema: input.schema.json
output_schema: output.schema.json
```

External functions do not declare `runtime`, `handler`, or `retries`. When the model calls one, Dari emits `tool.call_requested`. The user's app must send `tool.result_submitted` to resume the agent.

## Webhooks for external functions

Configure a webhook after deploying the agent:

```bash
dari agent webhook set <agent_id> https://example.com/dari/webhook
dari agent webhook get <agent_id>
dari agent webhook rotate-secret <agent_id>
dari agent webhook clear <agent_id>
```

The first `set` and every `rotate-secret` response includes a `signing_secret`. Store it immediately.

Webhook delivery shape:

```json
{
  "id": "sess_123:msg_456:call_abc",
  "type": "tool.call_requested",
  "session_id": "sess_123",
  "message_id": "msg_456",
  "tool_call_id": "call_abc",
  "tool_name": "lookup_ticket",
  "arguments": { "ticket_id": "T-1042" },
  "input_schema": { "type": "object" },
  "output_schema": { "type": "object" },
  "expires_at": "2026-05-07T18:30:00Z",
  "submit_url": "https://api.dari.dev/v1/sessions/sess_123/events"
}
```

Headers include:

```http
Dari-Webhook-Id: sess_123:msg_456:call_abc
Dari-Webhook-Timestamp: 1778178600
Dari-Webhook-Signature: v1=<hex-hmac-sha256>
```

Verify signatures by computing HMAC-SHA256 over:

```text
Dari-Webhook-Timestamp + "." + raw_request_body
```

Then submit the function result:

```bash
curl -X POST https://api.dari.dev/v1/sessions/sess_123/events \
  -H "Authorization: Bearer $DARI_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "type": "tool.result_submitted",
    "message_id": "msg_456",
    "tool_call_id": "call_abc",
    "is_error": false,
    "result": { "status": "open", "priority": "high" }
  }'
```

For errors, set `is_error: true` and put the error payload in `result`.

## Create and run sessions

Create a session:

```bash
dari session create --agent <agent_id-or-name>
dari session create --agent <agent_id-or-name> --name "debug run"
```

Create with per-session controls:

```bash
dari session create --agent <agent_id-or-name> \
  --name "prod smoke test" \
  --secret-env INTERNAL_API_TOKEN \
  --llm-api-key-env OPENROUTER_API_KEY \
  --internet-access
```

Send messages and inspect events:

```bash
dari session send <session_id-or-name> "hello"
dari session send <session_id-or-name> --stdin < message.txt
dari session get <session_id-or-name>
dari session events <session_id-or-name> --limit 50
```

If using a session name that is not globally unique, scope it with the agent:

```bash
dari session get "debug run" --agent <agent_id-or-name>
dari session send "debug run" "continue" --agent <agent_id-or-name>
dari session events "debug run" --agent <agent_id-or-name> --limit 50
```

Session-scoped secrets are only exposed to sandbox code if the manifest lists the name under `sandbox.secrets`. `--llm-api-key` / `--llm-api-key-env` affects model calls only and is not exposed to sandbox code.

## Scripted sessions and child-agent deploys

When writing shell scripts that deploy agents, create sessions, copy bundles, or send messages, start every script block with strict mode so failed `mkdir`, `cp`, `cat > file`, or CLI calls stop the script instead of printing a false success:

```bash
set -euo pipefail
```

For long prompts, use stdin. `dari session send` does not have a `--message` flag:

```bash
printf '%s\n' "$TASK" | dari session send "$session_id" --stdin
```

When creating sessions, use `--agent`, not `--agent-id`:

```bash
dari session create --agent "$agent_id" --name "$session_name"
```

When capturing JSON from the CLI, save or parse the full stdout. Do not pipe JSON through `head`, `tail`, or other truncating commands before parsing; that can turn valid JSON into invalid JSON. For deploys whose output will be parsed, use `--quiet` so progress text stays out of the captured result:

```bash
deploy_json="$WORK_ROOT/deploy.json"
dari deploy "$child_root" --quiet > "$deploy_json"
agent_id="$(python3 -c 'import json, sys; print(json.load(sys.stdin)["agent_id"])' < "$deploy_json")"
```

`dari session send` returns nested objects for the event, message, and session. It does not return top-level `id` or `status` fields for the created message. Parse message fields through `payload["message"]`:

```bash
send_json="$WORK_ROOT/send.json"
printf '%s\n' "$TASK" | dari session send "$session_id" --stdin > "$send_json"
python3 -c 'import json, sys
payload = json.load(sys.stdin)
print(payload["message"]["id"], payload["message"]["status"])' < "$send_json"
```

When a running Dari agent builds and deploys a child bundle from inside its sandbox, always put generated work under `/workspace`. If an override points somewhere unwritable, fall back to `/workspace/.dari-work`:

```bash
set -euo pipefail

WORK_ROOT="${DARI_WORK_ROOT:-/workspace/.dari-work}"
if ! mkdir -p "$WORK_ROOT" 2>/dev/null || ! touch "$WORK_ROOT/.write-test" 2>/dev/null; then
  WORK_ROOT="/workspace/.dari-work"
  mkdir -p "$WORK_ROOT"
  touch "$WORK_ROOT/.write-test"
fi
rm -f "$WORK_ROOT/.write-test"
```

Inside a deployed sandbox, prefer the source bundle at `/workspace/.dari/agent-resources/source-bundle` unless `DARI_SOURCE_BUNDLE_ROOT` points to an existing directory:

```bash
SOURCE="${DARI_SOURCE_BUNDLE_ROOT:-/workspace/.dari/agent-resources/source-bundle}"
[ -d "$SOURCE" ] || SOURCE="/workspace/.dari/agent-resources/source-bundle"
test -d "$SOURCE"
```

After copying and pruning a child bundle, verify it is deployable before calling `dari deploy`:

```bash
test -f "$child_root/dari.yml"
test -d "$child_root/skills"
test -d "$child_root/tools"
```

## HTTP API basics

Base URL:

```text
https://api.dari.dev/v1
```

Auth header:

```http
Authorization: Bearer $DARI_API_KEY
```

List agents:

```bash
curl https://api.dari.dev/v1/agents \
  -H "Authorization: Bearer $DARI_API_KEY"
```

Create a named session:

```bash
curl -X POST https://api.dari.dev/v1/agents/agt_123/sessions \
  -H "Authorization: Bearer $DARI_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"name":"debug run","internet_access":true}'
```

Send a user message:

```bash
curl -X POST https://api.dari.dev/v1/sessions/sess_123/events \
  -H "Authorization: Bearer $DARI_API_KEY" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: ticket-T-1042-message-1" \
  -d '{
    "type": "user.message",
    "content": [{ "type": "text", "text": "Summarize this ticket." }],
    "metadata": { "ticket_id": "T-1042" }
  }'
```

Useful endpoints:

```text
GET  /v1/agents
POST /v1/agents/{agent_id}/sessions
GET  /v1/sessions/{session_id}
POST /v1/sessions/{session_id}/events
GET  /v1/sessions/{session_id}/events
GET  /v1/sessions/{session_id}/stream
GET  /v1/sessions/{session_id}/transcript
GET  /v1/sessions/{session_id}/workspace.zip
PUT  /v1/agents/{agent_id}/webhook
POST /v1/agents/{agent_id}/webhook/rotate-secret
DELETE /v1/agents/{agent_id}/webhook
```

## Agent skills

Dari skills are Markdown playbooks bundled inside an agent. They are different from this editor-tool skill.

```text
skills/review/SKILL.md
```

```markdown
---
name: review
description: Review a pull request using the team's checklist.
---

Follow this checklist when reviewing a PR:
...
```

```yaml
# dari.yml
skills:
  - name: review
    path: skills/review
```

The `name` in `dari.yml` must match the `SKILL.md` frontmatter.

## Pi extensions

Use extensions when the user needs Pi runtime hooks such as intercepting tool calls, registering Pi-native tools, adding per-turn context, or reacting to lifecycle events.

```text
extensions/permission-gate/index.ts
```

```yaml
extensions:
  - name: permission-gate
    path: extensions/permission-gate
```

Each extension path must be exactly `extensions/<name>`. Use `index.ts`, `index.js`, or a `package.json` with `pi.extensions`.

## Storage-backed workspaces

Connect a GCS-backed workspace when sessions need persistent workspace storage:

```bash
dari storage connect gcs workspace \
  --bucket customer-bucket \
  --base-prefix dari/acme-prod \
  --service-account-key ./gcs-workspace-key.json
```

Reference it in the manifest:

```yaml
sandbox:
  storage_binding: workspace
```

## CI publishing

```yaml
name: Deploy Agent
on:
  push:
    branches: [main]
  workflow_dispatch:

jobs:
  deploy:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: curl -fsSL https://raw.githubusercontent.com/mupt-ai/dari-cli/main/install.sh | bash
      - run: dari deploy .
        env:
          DARI_API_KEY: ${{ secrets.DARI_API_KEY }}
```

## Common mistakes

- Putting raw secrets in `dari.yml`; use stored credential names.
- Adding `llm.api_key_secret` or `sandbox.provider_api_key_secret` when the user is not bringing their own LLM/E2B key.
- Using invalid built-in tool names; valid names are `read`, `bash`, `edit`, `write`, `grep`, `find`, `ls`.
- Naming a custom tool `read`, `bash`, `edit`, `write`, `grep`, `find`, or `ls`.
- Putting `runtime`, `handler`, or `retries` on an external tool.
- Forgetting that session secrets must also be listed in `sandbox.secrets` to reach sandbox code.
- Using non-env-var-safe secret names.
- Pointing `sandbox.dockerfile`, prompt paths, tool paths, skill paths, or extension paths outside the bundle.
- Writing generated sandbox work outside `/workspace`.
- Using `dari session create --agent-id`; the session command expects `--agent`.
- Using `dari session send --message`; send text positionally or with `--stdin`.
- Parsing truncated CLI JSON, such as JSON piped through `head`; parse the full response.
- Assuming webhook secrets can be fetched later; store them when returned.

## References

- Docs: https://docs.dari.dev
- CLI: https://docs.dari.dev/cli
- Manifest: https://docs.dari.dev/manifest
- API: https://docs.dari.dev/api-reference/overview
- Webhooks: https://docs.dari.dev/webhooks
- Tools/functions: https://docs.dari.dev/tools/dari-executed and https://docs.dari.dev/tools/external
- Built-ins: https://docs.dari.dev/tools/built-in
- Agent skills: https://docs.dari.dev/skills/overview
- Extensions: https://docs.dari.dev/extensions
- Storage: https://docs.dari.dev/connect-storage
