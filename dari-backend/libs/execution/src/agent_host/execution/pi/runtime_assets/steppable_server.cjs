const { pathToFileURL } = require('node:url');
const path = require('node:path');
const fs = require('node:fs');
const readline = require('node:readline');

const BAKED_PI_SDK_IMPORT = '/opt/dari-pi-sdk/node_modules/@mupt-ai/pi-coding-agent';
const BAKED_PI_AI_IMPORT = '/opt/dari-pi-sdk/node_modules/@earendil-works/pi-ai';
const BASETEN_BASE_URL = 'https://inference.baseten.co/v1';
const BASETEN_MODEL_METADATA = {
  'deepseek-ai/DeepSeek-V4-Pro': basetenModel('deepseek-ai/DeepSeek-V4-Pro', 'DeepSeek V4 Pro', 1.74, 3.48, 0.145, 131000, ['text']),
  'zai-org/GLM-5.2': basetenModel('zai-org/GLM-5.2', 'GLM 5.2', 1.5, 4.5, 0.3, 131000, ['text']),
  'zai-org/GLM-5.1': basetenModel('zai-org/GLM-5.1', 'GLM 5.1', 1.3, 4.3, 0.26, 202000, ['text']),
  'moonshotai/Kimi-K2.7-Code': basetenModel('moonshotai/Kimi-K2.7-Code', 'Kimi K2.7 Code', 0.95, 4, 0.16, 262000, ['text']),
  'moonshotai/Kimi-K2.6': basetenModel('moonshotai/Kimi-K2.6', 'Kimi K2.6', 0.95, 4, 0.16, 262000, ['text', 'image']),
  'nvidia/NVIDIA-Nemotron-3-Ultra-550B-A55B': basetenModel(
    'nvidia/NVIDIA-Nemotron-3-Ultra-550B-A55B',
    'Nemotron Ultra',
    0.6,
    2.4,
    0.12,
    202000,
    ['text'],
  ),
  'nvidia/Nemotron-120B-A12B': basetenModel('nvidia/Nemotron-120B-A12B', 'Nemotron Super', 0.3, 0.75, 0.06, 202000, ['text']),
  'openai/gpt-oss-120b': basetenModel('openai/gpt-oss-120b', 'OpenAI GPT OSS 120B', 0.1, 0.5, 0, 128000, ['text']),
};

function basetenModel(id, name, inputCost, outputCost, cacheReadCost, contextWindow, input) {
  return {
    id,
    name,
    provider: 'baseten',
    api: 'openai-completions',
    baseUrl: BASETEN_BASE_URL,
    reasoning: true,
    input,
    cost: { input: inputCost, output: outputCost, cacheRead: cacheReadCost, cacheWrite: 0 },
    contextWindow,
    maxTokens: contextWindow,
  };
}

async function importModule(packageRoot) {
  const modulePath = fs.existsSync(path.join(packageRoot, 'dist', 'index.js'))
    ? path.join(packageRoot, 'dist', 'index.js')
    : packageRoot;
  return await import(pathToFileURL(modulePath).href);
}

function tool(name, description, parameters) {
  return {
    name,
    label: name,
    description,
    parameters,
    executionMode: 'sequential',
    executionOwner: 'host',
    execute: async () => {
      throw new Error('Agent Host executes tools externally.');
    },
  };
}

function objectSchema(properties = {}, required = []) {
  return { type: 'object', properties, required, additionalProperties: true };
}

function buildTools(config) {
  const anyObj = objectSchema();
  const defs = [];
  const builtins = new Set(config.builtinTools || ['read', 'bash', 'edit', 'write']);
  if (builtins.has('read')) defs.push(tool('read', 'Read the contents of a file. Supports text files and images (jpg, png, gif, webp). Images are sent as attachments. For text files, output is truncated to 2000 lines or 50KB (whichever is hit first). Use offset/limit for large files. When you need the full file, continue with offset until complete.', objectSchema({ path: { type: 'string', description: 'Path to the file to read (relative or absolute)' }, offset: { type: 'number', description: 'Line number to start reading from (1-indexed)' }, limit: { type: 'number', description: 'Maximum number of lines to read' } }, ['path'])));
  if (builtins.has('bash')) defs.push(tool('bash', 'Execute a bash command in the current working directory. Returns stdout and stderr. Output is truncated to last 2000 lines or 50KB (whichever is hit first). If truncated, full output is saved to a temp file. Optionally provide a timeout in seconds.', objectSchema({ command: { type: 'string', description: 'Bash command to execute' }, timeout: { type: 'number', description: 'Timeout in seconds (optional, no default timeout)' } }, ['command'])));
  if (builtins.has('edit')) defs.push(tool('edit', 'Edit a single file using exact text replacement. Every edits[].oldText must match a unique, non-overlapping region of the original file. If two changes affect the same block or nearby lines, merge them into one edit instead of emitting overlapping edits. Do not include large unchanged regions just to connect distant changes.', anyObj));
  if (builtins.has('write')) defs.push(tool('write', 'Write content to a file. Creates the file if it doesn\'t exist, overwrites if it does. Automatically creates parent directories.', objectSchema({ path: { type: 'string', description: 'Path to the file to write (relative or absolute)' }, content: { type: 'string', description: 'Content to write to the file' } }, ['path', 'content'])));
  if (builtins.has('grep')) defs.push(tool('grep', 'Search file contents for a pattern. Returns matching lines with file paths and line numbers. Respects .gitignore. Output is truncated to 100 matches or 50KB (whichever is hit first). Long lines are truncated to 500 chars.', anyObj));
  if (builtins.has('find')) defs.push(tool('find', 'Search for files by glob pattern. Returns matching file paths relative to the search directory. Respects .gitignore. Output is truncated to 1000 results or 50KB (whichever is hit first).', anyObj));
  if (builtins.has('ls')) defs.push(tool('ls', 'List directory contents. Returns entries sorted alphabetically, with \'/\' suffix for directories. Includes dotfiles. Output is truncated to 500 entries or 50KB (whichever is hit first).', anyObj));
  for (const custom of [...(config.hostCustomTools || []), ...(config.externalCustomTools || [])]) {
    defs.push(tool(custom.name, custom.description || custom.name, custom.input_schema_json || anyObj));
  }
  return defs;
}

function promptText(input) {
  const content = input?.message?.content;
  if (!Array.isArray(content)) return '';
  return content
    .filter((part) => part?.type === 'text' && typeof part.text === 'string')
    .map((part) => part.text)
    .join('\n');
}

async function applyBeforeAgentStart(session, input) {
  if (input?.type !== 'user_message') return;
  const runner = session.extensionRunner;
  if (!runner?.hasHandlers?.('before_agent_start')) return;
  const result = await runner.emitBeforeAgentStart(
    promptText(input),
    undefined,
    session.agent.state.systemPrompt || '',
    {},
  );
  if (result?.systemPrompt) session.agent.state.systemPrompt = result.systemPrompt;
}

function resolveModel(piAi, config) {
  const modelId = config.llmConfig?.model || 'openai/gpt-5.5';
  const baseUrl = config.llmConfig?.base_url || config.llmConfig?.baseUrl;
  const headers = stringRecord(config.llmConfig?.headers);
  const provider = config.llmConfig?.provider || inferProvider(modelId, baseUrl);
  const nativeId = nativeModelId(provider, modelId);
  const normalizedNativeId = normalizeNativeModelId(provider, nativeId);
  const registered = resolveRegisteredModel(piAi, provider, modelId, nativeId, normalizedNativeId);
  const model = registered || { provider, id: normalizedNativeId, api: defaultApi(provider), input: ['text'] };
  return {
    ...(baseUrl ? { ...model, baseUrl } : model),
    ...(headers ? { headers } : {}),
    dariRequestModelId: modelId,
  };
}

function stringRecord(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined;
  const entries = Object.entries(value).filter(([, entry]) => typeof entry === 'string');
  return entries.length > 0 ? Object.fromEntries(entries) : undefined;
}

function inferProvider(modelId, baseUrl) {
  if (baseUrl) return 'baseten';
  if (modelId.startsWith('openai/')) return 'openai';
  if (modelId.startsWith('anthropic/')) return 'anthropic';
  return 'baseten';
}

function nativeModelId(provider, modelId) {
  const prefix = `${provider}/`;
  return modelId.startsWith(prefix) ? modelId.slice(prefix.length) : modelId;
}

function normalizeNativeModelId(provider, modelId) {
  if (provider !== 'anthropic') return modelId;
  return modelId.replace(/(?<=\d)\.(?=\d)/g, '-');
}

function basetenModelMetadata(provider, nativeId) {
  if (provider !== 'baseten') return undefined;
  return BASETEN_MODEL_METADATA[nativeId];
}

function resolveRegisteredModel(piAi, provider, modelId, nativeId, normalizedNativeId) {
  const registered = (
    piAi.getModel?.(provider, nativeId)
    || (normalizedNativeId === nativeId ? undefined : piAi.getModel?.(provider, normalizedNativeId))
    || piAi.getModel?.(provider, modelId)
    || (isDirectProvider(provider) ? undefined : piAi.getModel?.('baseten', modelId))
  );
  return basetenModelMetadata(provider, normalizedNativeId) || registered;
}

function isDirectProvider(provider) {
  return provider === 'openai' || provider === 'anthropic';
}

function defaultApi(provider) {
  if (provider === 'openai') return 'openai-responses';
  if (provider === 'anthropic') return 'anthropic-messages';
  return 'openai-completions';
}

function normalizeToolResult(result) {
  if (result && typeof result === 'object' && Array.isArray(result.content)) return result;
  return {
    content: [{ type: 'text', text: typeof result === 'string' ? result : JSON.stringify(result) }],
    details: result,
  };
}

function workspacePath(cwd, input) {
  if (typeof input !== 'string' || input.length === 0) return cwd;
  return path.isAbsolute(input) ? input : path.resolve(cwd, input);
}

function buildManagedSkills(pi, config, cwd) {
  if (!Array.isArray(config.managedSkills) || config.managedSkills.length === 0) return [];
  return config.managedSkills
    .filter((skill) => skill && typeof skill.name === 'string' && typeof skill.description === 'string')
    .map((skill) => {
      const filePath = workspacePath(cwd, skill.location);
      const baseDir = workspacePath(cwd, skill.base_dir || path.dirname(skill.location || ''));
      const sourceInfo = typeof pi.createSyntheticSourceInfo === 'function'
        ? pi.createSyntheticSourceInfo(filePath, { source: 'managed', scope: 'project', origin: 'top-level', baseDir })
        : { path: filePath, source: 'managed', scope: 'project', origin: 'top-level', baseDir };
      return {
        name: skill.name,
        description: skill.description,
        filePath,
        baseDir,
        sourceInfo,
        disableModelInvocation: skill.disable_model_invocation === true,
      };
    });
}

async function buildResourceLoader(pi, config, cwd, agentDir, settingsManager) {
  if (typeof pi.DefaultResourceLoader !== 'function') return undefined;
  const managedSkills = buildManagedSkills(pi, config, cwd);
  const managedSkillNames = new Set(managedSkills.map((skill) => skill.name));
  const resourceLoader = new pi.DefaultResourceLoader({
    cwd,
    agentDir,
    settingsManager,
    systemPrompt: typeof config.systemPrompt === 'string' ? config.systemPrompt : undefined,
    appendSystemPrompt: typeof config.agentsMd === 'string' && config.agentsMd.length > 0 ? [config.agentsMd] : [],
    noContextFiles: true,
    noSkills: true,
    skillsOverride: (base) => ({
      skills: [...managedSkills, ...base.skills.filter((skill) => !managedSkillNames.has(skill.name))],
      diagnostics: base.diagnostics,
    }),
  });
  await resourceLoader.reload();
  return resourceLoader;
}

function eventPayload(event) {
  if (!event || typeof event !== 'object') return { type: 'unknown', data: event };
  return event;
}

function commandForNextAction(nextAction) {
  switch (nextAction) {
    case 'run_assistant_turn':
    case 'prepare_provider_request':
    case 'prepare_tool_calls':
    case 'finalize_turn':
    case 'run_post_turn':
    case 'run_compaction':
      return { type: nextAction };
    default:
      return undefined;
  }
}

function toolAction(request) {
  return {
    type: 'call_tool',
    callId: request.toolCallId,
    toolCallId: request.toolCallId,
    tool: request.toolName,
    input: request.args ?? request.rawArguments,
  };
}

function createDariSteppableSession(session) {
  return {
    dispose: () => session.dispose(),
    restore: (snapshot) => session.restore(snapshot),
    snapshot: () => session.snapshot(),
    executeTool: (callId) => session.executeTool(callId),
    advance: (input) => advanceWithDariCompaction(session, input),
  };
}

function streamFromAssistantMessage(message) {
  return {
    async *[Symbol.asyncIterator]() {
      yield { type: 'done', message };
    },
    result: async () => message,
  };
}

function importedPiAiStreamFn(piAi) {
  if (typeof piAi.complete !== 'function') return undefined;
  return async (model, context, options) => streamFromAssistantMessage(await piAi.complete(model, context, options));
}

async function advanceWithDariCompaction(session, input) {
  // Agent Host owns the durable driver, so manual_compact is an adapter-only
  // command that maps to the public AgentSession.compact() API.
  if (!input || input.type !== 'manual_compact') return await session.advance(input);

  const before = session.snapshot();
  const retryPendingLlm = isPendingLlmSnapshot(before);
  const compactionResult = await session.compact(input.instructions || undefined);
  const after = session.snapshot();
  const compactionEvent = { type: 'manual_compaction', result: compactionResult };

  if (!retryPendingLlm) {
    return {
      state: after,
      events: [compactionEvent],
      nextAction: { type: 'wait_for_user' },
    };
  }

  session.restore(providerRetrySnapshotAfterCompaction(after));
  const retried = await session.advance({ type: 'resume' });
  return { ...retried, events: [compactionEvent, ...(retried.events || [])] };
}

function isPendingLlmSnapshot(snapshot) {
  return snapshot?.schemaVersion === 1
    && snapshot.phase === 'awaiting_llm'
    && snapshot.pendingAction?.type === 'call_llm';
}

function providerRetrySnapshotAfterCompaction(snapshot) {
  // Compaction runs through AgentSession and leaves the agent waiting for a new
  // user turn. Restore the steppable boundary so the durable driver can retry
  // the provider request against the compacted transcript.
  if (snapshot?.schemaVersion !== 1) throw new Error('Unsupported steppable snapshot after compaction.');
  return {
    ...snapshot,
    phase: 'awaiting_llm',
    pendingAction: undefined,
    pendingTool: undefined,
    pendingToolCalls: [],
    completedToolResults: [],
    currentAssistantMessage: undefined,
  };
}

async function main() {
  const pi = await importModule(BAKED_PI_SDK_IMPORT);
  const piAi = await importModule(process.env.DARI_PI_AI_IMPORT || BAKED_PI_AI_IMPORT);
  const config = JSON.parse(process.env.DARI_STEPPABLE_CONFIG_JSON || '{}');
  const cwd = process.env.DARI_SANDBOX_WORKSPACE_ROOT || '/workspace';
  const agentDir = path.join(cwd, '.pi', 'agent');
  const model = resolveModel(piAi, config);
  const settingsManager = pi.SettingsManager.inMemory();
  const authStorage = pi.AuthStorage.create();
  authStorage.setRuntimeApiKey(model.provider || 'baseten', 'agent-host-external-provider');
  const extensionPaths = [config.extensionDirectory]
    .filter((candidate) => typeof candidate === 'string' && candidate.length > 0)
    .filter((candidate) => fs.existsSync(candidate));
  if (extensionPaths.length && typeof settingsManager.setProjectExtensionPaths === 'function') {
    settingsManager.setProjectExtensionPaths(extensionPaths);
  }
  const resourceLoader = await buildResourceLoader(pi, config, cwd, agentDir, settingsManager);
  const runtime = await pi.createSteppableSession({
    cwd,
    agentDir,
    authStorage,
    sessionManager: pi.SessionManager.inMemory(cwd),
    settingsManager,
    resourceLoader,
    model,
    tools: [
      ...(config.builtinTools || ['read', 'bash', 'edit', 'write']),
      ...(config.hostCustomTools || []).map((t) => t.name),
      ...(config.externalCustomTools || []).map((t) => t.name),
    ],
    customTools: buildTools(config),
  });
  const session = runtime.session;
  session.agent.providerExecution = 'external';
  if (process.env.DARI_PI_AI_IMPORT) {
    const streamFn = importedPiAiStreamFn(piAi);
    if (streamFn) session.agent.streamFn = streamFn;
  }
  if (!resourceLoader) {
    session.agent.state.systemPrompt = [config.systemPrompt, config.agentsMd].filter(Boolean).join('\n\n');
  }
  session.agent.state.tools = session.agent.state.tools.map((t) => ({ ...t, executionOwner: 'host' }));
  if (typeof session.bindExtensions === 'function') await session.bindExtensions({});

  await pi.runSteppableRpcMode({ ...runtime, session: createDariSteppableSession(session) });
}

main().catch((error) => { console.error(error?.stack || String(error)); process.exit(1); });
