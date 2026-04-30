"""Run upstream PI steppable RPC as a long-lived sandbox process."""

from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import uuid4

from agent_host.contracts import (
    PiSteppableAdvanceRequest,
    PiSteppableAdvanceResult,
    PiSteppableState,
    PreparedSessionExecution,
    SessionTurnEvent,
)

from ..runtime.environment import SessionRuntimeEnvironmentResolver
from ..sandboxes.sessions import SessionSandboxManager
from .snapshot_store import ObjectStorePiWorkflowSnapshotStore

_RPC_DIR = PurePosixPath(".dari") / "agent-resources" / "pi-steppable-rpc"
_SERVER = _RPC_DIR / "server.cjs"
_CLIENT = _RPC_DIR / "client.cjs"
_IN = _RPC_DIR / "rpc.in"
_OUT = _RPC_DIR / "rpc.out"
_ERR = _RPC_DIR / "rpc.err"
_PID = _RPC_DIR / "rpc.pid"


class PiSteppableRpcExecutor:
    """Execute upstream PI steppable RPC inside the session sandbox."""

    def __init__(
        self,
        *,
        session_sandbox_manager: SessionSandboxManager,
        runtime_environment_resolver: SessionRuntimeEnvironmentResolver,
        snapshot_store: ObjectStorePiWorkflowSnapshotStore,
        timeout_seconds: int = 1800,
        pi_sdk_import: str | None = None,
    ) -> None:
        self._session_sandbox_manager = session_sandbox_manager
        self._runtime_environment_resolver = runtime_environment_resolver
        self._snapshot_store = snapshot_store
        self._timeout_seconds = timeout_seconds
        self._pi_sdk_import = pi_sdk_import

    async def advance(
        self,
        *,
        prepared: PreparedSessionExecution,
        request: PiSteppableAdvanceRequest,
    ) -> PiSteppableAdvanceResult:
        runtime_environment = (
            await self._runtime_environment_resolver.build_sandbox_environment(
                prepared.session_id
            )
        )
        acquisition = (
            await self._session_sandbox_manager.acquire_for_prepared_execution(
                prepared,
                runtime_environment=runtime_environment,
            )
        )
        sandbox = acquisition.sandbox
        await self._install_rpc_files(sandbox)
        pi_sdk_import = await self._install_pi_sdk_if_needed(sandbox)
        await self._ensure_started(
            sandbox,
            runtime_environment,
            prepared,
            pi_sdk_import=pi_sdk_import,
        )

        if request.state.snapshot_ref is not None:
            snapshot = await self._snapshot_store.read_steppable_snapshot(
                request.state.snapshot_ref
            )
            await self._rpc(sandbox, {"type": "restore", "snapshot": snapshot.snapshot})

        response = await self._rpc(
            sandbox,
            {"type": "advance", "input": request.input_json},
        )
        result = _require_dict(response, "data")
        state_json = _require_dict(result, "state")
        snapshot_ref = await self._snapshot_store.write_steppable_snapshot(
            session_id=request.state.session_id,
            snapshot=state_json,
        )
        next_action = _require_dict(result, "nextAction")
        events = tuple(_normalize_events(result.get("events")))
        return PiSteppableAdvanceResult(
            state=PiSteppableState(
                session_id=request.state.session_id,
                message_id=request.state.message_id,
                attempt=request.state.attempt,
                snapshot_ref=snapshot_ref,
            ),
            events=events,
            next_action_json=next_action,
        )

    async def _install_rpc_files(self, sandbox: Any) -> None:
        root = PurePosixPath(sandbox.workspace_root)
        await sandbox.make_dir(str(root / _RPC_DIR))
        await sandbox.write_file(str(root / _SERVER), _SERVER_JS)
        await sandbox.write_file(str(root / _CLIENT), _CLIENT_JS)

    async def _install_pi_sdk_if_needed(self, sandbox: Any) -> str | None:
        if not self._pi_sdk_import:
            return None
        local_import = Path(self._pi_sdk_import)
        if not local_import.is_absolute() or not local_import.exists():
            return self._pi_sdk_import

        baked_check = await sandbox.run_command(
            command=(
                "bash",
                "-lc",
                f"test -f {json.dumps(str(local_import / 'package.json'))}",
            ),
            envs={},
            timeout_seconds=10,
        )
        if baked_check.exit_code == 0:
            return self._pi_sdk_import

        package_version = _package_version(local_import)
        if package_version is None:
            return self._pi_sdk_import

        root = PurePosixPath(sandbox.workspace_root)
        remote_root = root / ".dari" / "pi-sdk"
        remote_marker = remote_root / ".installed"
        remote_import = remote_root / "node_modules" / "@mupt-ai" / "pi-coding-agent"

        check = await sandbox.run_command(
            command=("bash", "-lc", f"test -f {json.dumps(str(remote_marker))}"),
            envs={},
            timeout_seconds=10,
        )
        if check.exit_code == 0:
            return str(remote_import)

        install = f"""
set -eu
rm -rf {json.dumps(str(remote_root))}
mkdir -p {json.dumps(str(remote_root))}
cd {json.dumps(str(remote_root))}
npm init -y >/dev/null
npm install --ignore-scripts --no-fund --no-audit --loglevel=error --no-save \
  @mariozechner/pi-ai \
  @mupt-ai/pi-agent-core@{package_version} \
  @mupt-ai/pi-coding-agent@{package_version}
touch {json.dumps(str(remote_marker))}
"""
        result = await sandbox.run_command(
            command=("bash", "-lc", install),
            envs={},
            timeout_seconds=300,
        )
        if result.exit_code != 0:
            raise RuntimeError(
                f"Failed to install PI SDK in sandbox: {result.stderr or result.stdout}"
            )
        return str(remote_import)

    async def _ensure_started(
        self,
        sandbox: Any,
        runtime_environment: dict[str, str],
        prepared: PreparedSessionExecution,
        *,
        pi_sdk_import: str | None,
    ) -> None:
        root = PurePosixPath(sandbox.workspace_root)
        envs = dict(runtime_environment)
        envs.update(
            {
                "DARI_SANDBOX_WORKSPACE_ROOT": sandbox.workspace_root,
                "DARI_STEPPABLE_CONFIG_JSON": json.dumps(
                    _build_steppable_config(prepared), separators=(",", ":")
                ),
            }
        )
        if pi_sdk_import:
            envs["DARI_PI_SDK_IMPORT"] = pi_sdk_import
        script = f"""
set -eu
mkdir -p {json.dumps(str(root / _RPC_DIR))}
if [ -f {json.dumps(str(root / _PID))} ]; then
  kill "$(cat {json.dumps(str(root / _PID))})" 2>/dev/null || true
fi
rm -f {json.dumps(str(root / _IN))} {json.dumps(str(root / _OUT))} {json.dumps(str(root / _ERR))} {json.dumps(str(root / _PID))}
mkfifo {json.dumps(str(root / _IN))}
: > {json.dumps(str(root / _OUT))}
: > {json.dumps(str(root / _ERR))}
nohup sh -c 'while true; do cat "$1"; done | node "$2" >> "$3" 2>> "$4"' sh {json.dumps(str(root / _IN))} {json.dumps(str(root / _SERVER))} {json.dumps(str(root / _OUT))} {json.dumps(str(root / _ERR))} >/dev/null 2>&1 &
echo $! > {json.dumps(str(root / _PID))}
sleep 0.2
kill -0 "$(cat {json.dumps(str(root / _PID))})" 2>/dev/null || (cat {json.dumps(str(root / _ERR))} >&2; exit 1)
"""
        result = await sandbox.run_command(
            command=("bash", "-lc", script),
            envs=envs,
            timeout_seconds=30,
        )
        if result.exit_code != 0:
            raise RuntimeError(
                f"Failed to start PI steppable RPC: {result.stderr or result.stdout}"
            )

    async def _rpc(self, sandbox: Any, command: dict[str, Any]) -> dict[str, Any]:
        root = PurePosixPath(sandbox.workspace_root)
        request_id = str(uuid4())
        payload = {"id": request_id, **command}
        result = await sandbox.run_command(
            command=(
                "node",
                str(root / _CLIENT),
                str(root / _IN),
                str(root / _OUT),
                request_id,
            ),
            envs={},
            timeout_seconds=self._timeout_seconds,
            stdin_text=json.dumps(payload, separators=(",", ":")),
        )
        if result.exit_code != 0:
            raise RuntimeError(
                f"PI steppable RPC request failed: {result.stderr or result.stdout}"
            )
        decoded = json.loads(result.stdout or "{}")
        if not isinstance(decoded, dict):
            raise RuntimeError("PI steppable RPC response must be an object.")
        if decoded.get("success") is False:
            raise RuntimeError(str(decoded.get("error") or "PI steppable RPC failed"))
        return decoded


def build_user_message(message_parts: list[dict[str, Any]]) -> dict[str, Any]:
    content: list[dict[str, Any]] = []
    for part in message_parts:
        kind = part.get("type")
        if kind == "text":
            text = part.get("text")
            if isinstance(text, str) and text:
                content.append({"type": "text", "text": text})
        elif kind == "file":
            content.append(
                {"type": "text", "text": _attachment_reference(part, "file")}
            )
        elif kind == "image":
            content.append(
                {"type": "text", "text": _attachment_reference(part, "image")}
            )
            image = {
                "type": "image",
                "mimeType": part.get("mimeType") or part.get("content_type"),
                "bucket": part.get("bucket"),
                "storageKey": part.get("storage_key") or part.get("storageKey"),
                "fileId": part.get("file_id"),
            }
            content.append({k: v for k, v in image.items() if v is not None})
    if not content:
        content.append({"type": "text", "text": ""})
    return {"role": "user", "content": content}


def _attachment_reference(part: dict[str, Any], kind: str) -> str:
    lines = [
        "Attached image available in the workspace."
        if kind == "image"
        else "Attached file available in the workspace.",
        f"file_id: {part.get('file_id')}",
        f"filename: {part.get('filename')}",
        f"workspace_path: {part.get('workspace_path')}",
    ]
    if part.get("content_type"):
        lines.append(f"content_type: {part.get('content_type')}")
    if isinstance(part.get("size_bytes"), int):
        lines.append(f"size_bytes: {part.get('size_bytes')}")
    if kind == "image":
        lines.append("This image is also included as native image input.")
    return "\n".join(lines)


def _build_steppable_config(prepared: PreparedSessionExecution) -> dict[str, Any]:
    metadata = prepared.version_runtime_metadata_json or {}
    managed = (
        ((metadata.get("agent_host") or {}).get("managed_resources") or {})
        if isinstance(metadata, dict)
        else {}
    )
    tool_profile = managed.get("tool_profile") if isinstance(managed, dict) else None
    builtin_tools = (
        (tool_profile or {}).get("builtin_tools")
        if isinstance(tool_profile, dict)
        else None
    )
    return {
        "systemPrompt": managed.get("system_prompt")
        if isinstance(managed, dict)
        else None,
        "agentsMd": managed.get("agents_md") if isinstance(managed, dict) else None,
        "builtinTools": builtin_tools or ["read", "bash", "edit", "write"],
        "llmConfig": prepared.llm_config_json,
        "managedCustomTools": [asdict(tool) for tool in prepared.managed_custom_tools],
        "managedSkills": [asdict(skill) for skill in prepared.managed_skills],
    }


def _normalize_events(payload: object) -> list[SessionTurnEvent]:
    if not isinstance(payload, list):
        return []
    events: list[SessionTurnEvent] = []
    for item in payload:
        if isinstance(item, dict) and isinstance(item.get("type"), str):
            event_type = item["type"]
            data = dict(item)
            data.pop("type", None)
            events.append(SessionTurnEvent(event_type=f"pi.{event_type}", data=data))
    return events


def _package_version(import_path: Path) -> str | None:
    package_json = import_path / "package.json"
    if not package_json.exists():
        return None
    try:
        payload = json.loads(package_json.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    version = payload.get("version")
    return version if isinstance(version, str) and version else None


def _require_dict(payload: dict[str, Any], key: str) -> dict[str, Any]:
    value = payload.get(key)
    if not isinstance(value, dict):
        raise RuntimeError(f"PI steppable RPC field {key!r} must be an object.")
    return value


_SERVER_JS = r"""
const { pathToFileURL } = require('node:url');
const path = require('node:path');
const fs = require('node:fs');

async function importPi() {
  const spec = process.env.DARI_PI_SDK_IMPORT || '@mupt-ai/pi-coding-agent';
  if (spec.startsWith('/') || spec.startsWith('.')) {
    const resolved = path.resolve(spec);
    const modulePath = fs.existsSync(path.join(resolved, 'dist', 'index.js')) ? path.join(resolved, 'dist', 'index.js') : resolved;
    return await import(pathToFileURL(modulePath).href);
  }
  return await import(spec);
}

function tool(name, description, parameters) {
  return { name, label: name, description, parameters, executionMode: 'sequential', execute: async () => { throw new Error('Agent Host executes tools externally.'); } };
}

function objectSchema(properties = {}, required = []) {
  return { type: 'object', properties, required, additionalProperties: true };
}

function buildTools(config) {
  const anyObj = objectSchema();
  const defs = [];
  const builtins = new Set(config.builtinTools || ['read','bash','edit','write']);
  if (builtins.has('read')) defs.push(tool('read', 'Read file contents', objectSchema({ path: { type: 'string' }, offset: { type: 'number' }, limit: { type: 'number' } }, ['path'])));
  if (builtins.has('bash')) defs.push(tool('bash', 'Execute a bash command', objectSchema({ command: { type: 'string' }, timeout: { type: 'number' } }, ['command'])));
  if (builtins.has('edit')) defs.push(tool('edit', 'Edit files using exact text replacement', anyObj));
  if (builtins.has('write')) defs.push(tool('write', 'Create or overwrite files', objectSchema({ path: { type: 'string' }, content: { type: 'string' } }, ['path', 'content'])));
  if (builtins.has('grep')) defs.push(tool('grep', 'Search file contents', anyObj));
  if (builtins.has('find')) defs.push(tool('find', 'Find files by name or path', anyObj));
  if (builtins.has('ls')) defs.push(tool('ls', 'List directory contents', anyObj));
  for (const custom of config.managedCustomTools || []) defs.push(tool(custom.name, custom.description || custom.name, custom.input_schema_json || anyObj));
  return defs;
}

function promptText(input) {
  const content = input?.message?.content;
  if (!Array.isArray(content)) return '';
  return content.filter((part) => part?.type === 'text' && typeof part.text === 'string').map((part) => part.text).join('\n');
}

async function applyBeforeAgentStart(session, input) {
  if (input?.type !== 'user_message') return;
  const runner = session.extensionRunner;
  if (!runner?.hasHandlers?.('before_agent_start')) return;
  const result = await runner.emitBeforeAgentStart(
    promptText(input),
    undefined,
    session.agent.state.systemPrompt || '',
    {}
  );
  if (result?.systemPrompt) session.agent.state.systemPrompt = result.systemPrompt;
}

async function main() {
  const pi = await importPi();
  const config = JSON.parse(process.env.DARI_STEPPABLE_CONFIG_JSON || '{}');
  const cwd = process.env.DARI_SANDBOX_WORKSPACE_ROOT || '/workspace';
  const modelId = config.llmConfig?.model || 'gpt-5.4';
  const model = pi.getModel ? (pi.getModel('openai', modelId) || pi.getModel('openrouter', modelId)) : undefined;
  const settingsManager = pi.SettingsManager.inMemory();
  const extensionPaths = [
    path.join(cwd, '.pi', 'extensions'),
    path.join(cwd, '.dari', 'agent-resources', 'source-bundle', '.pi', 'extensions'),
    path.join('/bundle', '.pi', 'extensions'),
  ].filter((candidate) => fs.existsSync(candidate));
  if (extensionPaths.length && typeof settingsManager.setProjectExtensionPaths === 'function') {
    settingsManager.setProjectExtensionPaths(extensionPaths);
  }
  const result = await pi.createSteppableSession({
    cwd,
    agentDir: path.join(cwd, '.pi', 'agent'),
    sessionManager: pi.SessionManager.inMemory(cwd),
    settingsManager,
    model: model || { provider: 'openai', id: modelId, api: 'openai-responses', input: ['text'] },
    tools: [...(config.builtinTools || ['read','bash','edit','write']), ...(config.managedCustomTools || []).map(t => t.name)],
    customTools: buildTools(config),
  });
  const session = result.session;
  session.agent.state.systemPrompt = [config.systemPrompt, config.agentsMd].filter(Boolean).join('\n\n');
  session.agent.state.tools = session.agent.state.tools.map((t) => ({ ...t, execution: 'external' }));
  if (typeof session.bindExtensions === 'function') {
    await session.bindExtensions({});
  }
  const originalAdvance = session.advance.bind(session);
  session.advance = async (input) => {
    await applyBeforeAgentStart(session, input);
    return originalAdvance(input);
  };
  await pi.runSteppableRpcMode(result);
}
main().catch((error) => { console.error(error?.stack || String(error)); process.exit(1); });
"""

_CLIENT_JS = r"""
const fs = require('node:fs');
const [,, inPath, outPath, id] = process.argv;
const payload = fs.readFileSync(0, 'utf8').trim() + '\n';
fs.appendFileSync(inPath, payload);
const start = Date.now();
let offset = 0;
while (Date.now() - start < 30 * 60 * 1000) {
  if (fs.existsSync(outPath)) {
    const text = fs.readFileSync(outPath, 'utf8');
    const chunk = text.slice(offset);
    offset = text.length;
    for (const line of chunk.split('\n')) {
      if (!line.trim()) continue;
      try {
        const msg = JSON.parse(line);
        if (msg.id === id) { process.stdout.write(JSON.stringify(msg)); process.exit(0); }
      } catch {}
    }
  }
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 100);
}
console.error(`Timed out waiting for PI steppable response ${id}`);
process.exit(124);
"""
