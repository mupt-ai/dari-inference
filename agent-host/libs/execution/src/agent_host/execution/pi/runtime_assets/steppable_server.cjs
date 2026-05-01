const { pathToFileURL } = require('node:url');
const path = require('node:path');
const fs = require('node:fs');
const readline = require('node:readline');

const BAKED_PI_SDK_IMPORT = '/opt/dari-pi-sdk/node_modules/@mupt-ai/pi-coding-agent';
const BAKED_PI_AI_IMPORT = '/opt/dari-pi-sdk/node_modules/@mariozechner/pi-ai';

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
  if (builtins.has('read')) defs.push(tool('read', 'Read file contents', objectSchema({ path: { type: 'string' }, offset: { type: 'number' }, limit: { type: 'number' } }, ['path'])));
  if (builtins.has('bash')) defs.push(tool('bash', 'Execute a bash command', objectSchema({ command: { type: 'string' }, timeout: { type: 'number' } }, ['command'])));
  if (builtins.has('edit')) defs.push(tool('edit', 'Edit files using exact text replacement', anyObj));
  if (builtins.has('write')) defs.push(tool('write', 'Create or overwrite files', objectSchema({ path: { type: 'string' }, content: { type: 'string' } }, ['path', 'content'])));
  if (builtins.has('grep')) defs.push(tool('grep', 'Search file contents', anyObj));
  if (builtins.has('find')) defs.push(tool('find', 'Find files by name or path', anyObj));
  if (builtins.has('ls')) defs.push(tool('ls', 'List directory contents', anyObj));
  for (const custom of config.managedCustomTools || []) {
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
  const provider = config.llmConfig?.provider || 'openrouter';
  return (
    piAi.getModel?.(provider, modelId)
    || piAi.getModel?.('openrouter', modelId)
    || piAi.getModel?.('openai', modelId)
    || { provider, id: modelId, api: 'openai-completions', input: ['text'] }
  );
}

function normalizeToolResult(result) {
  if (result && typeof result === 'object' && Array.isArray(result.content)) return result;
  return {
    content: [{ type: 'text', text: typeof result === 'string' ? result : JSON.stringify(result) }],
    details: result,
  };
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

async function main() {
  const pi = await importModule(BAKED_PI_SDK_IMPORT);
  const piAi = await importModule(process.env.DARI_PI_AI_IMPORT || BAKED_PI_AI_IMPORT);
  const config = JSON.parse(process.env.DARI_STEPPABLE_CONFIG_JSON || '{}');
  const cwd = process.env.DARI_SANDBOX_WORKSPACE_ROOT || '/workspace';
  const model = resolveModel(piAi, config);
  const settingsManager = pi.SettingsManager.inMemory();
  const authStorage = pi.AuthStorage.create();
  authStorage.setRuntimeApiKey(model.provider || 'openrouter', 'agent-host-external-provider');
  const extensionPaths = [config.extensionDirectory]
    .filter((candidate) => typeof candidate === 'string' && candidate.length > 0)
    .filter((candidate) => fs.existsSync(candidate));
  if (extensionPaths.length && typeof settingsManager.setProjectExtensionPaths === 'function') {
    settingsManager.setProjectExtensionPaths(extensionPaths);
  }
  const runtime = await pi.createAgentSession({
    cwd,
    agentDir: path.join(cwd, '.pi', 'agent'),
    authStorage,
    sessionManager: pi.SessionManager.inMemory(cwd),
    settingsManager,
    model,
    tools: [...(config.builtinTools || ['read', 'bash', 'edit', 'write']), ...(config.managedCustomTools || []).map((t) => t.name)],
    customTools: buildTools(config),
  });
  const session = runtime.session;
  session.agent.providerExecution = 'external';
  session.agent.state.systemPrompt = [config.systemPrompt, config.agentsMd].filter(Boolean).join('\n\n');
  session.agent.state.tools = session.agent.state.tools.map((t) => ({ ...t, executionOwner: 'host' }));
  if (typeof session.bindExtensions === 'function') await session.bindExtensions({});

  let state;

  async function advance(input) {
    const events = [];
    let command;
    if (input?.type === 'user_message') {
      await applyBeforeAgentStart(session, input);
      state = await pi.initializeSessionLoopState([input.message], runtime);
      command = { type: 'prepare_prompt' };
    } else if (input?.type === 'llm_result') {
      command = { type: 'complete_provider_response', message: input.message };
    } else if (input?.type === 'tool_result') {
      command = {
        type: 'complete_tool_call',
        toolCallId: input.callId,
        result: normalizeToolResult(input.result),
        isError: !!input.isError,
      };
    } else {
      throw new Error(`Unsupported advance input type ${input?.type}`);
    }
    if (!state) throw new Error('PI steppable state is missing.');

    for (let i = 0; i < 100; i += 1) {
      const result = await pi.stepSessionLoop(state, command, runtime);
      state = result.state;
      events.push(...(result.coreEvents || []).map(eventPayload));
      events.push(...(result.sessionEvents || []).map(eventPayload));

      if (result.providerRequest) {
        return {
          state,
          events,
          nextAction: {
            type: 'call_llm',
            callId: 'provider',
            request: result.providerRequest,
          },
        };
      }
      if (result.toolExecutionRequests?.length) {
        return {
          state,
          events,
          nextAction: toolAction(result.toolExecutionRequests[0]),
        };
      }
      if (result.nextAction === 'completed') {
        return { state, events, nextAction: { type: 'wait_for_user' } };
      }
      if (result.nextAction === 'failed') {
        return {
          state,
          events,
          nextAction: {
            type: 'error',
            error: { message: 'PI stepped session failed.' },
          },
        };
      }
      command = commandForNextAction(result.nextAction);
      if (!command) throw new Error(`Unsupported PI next action ${result.nextAction}`);
    }
    throw new Error('PI stepped session exceeded maximum internal steps.');
  }

  const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
  for await (const line of rl) {
    if (!line.trim()) continue;
    let request;
    try {
      request = JSON.parse(line);
      let data;
      if (request.type === 'restore') {
        state = request.snapshot?.state || request.snapshot;
        data = { restored: true };
      } else if (request.type === 'advance') {
        data = await advance(request.input);
      } else {
        throw new Error(`Unsupported PI RPC request ${request.type}`);
      }
      process.stdout.write(JSON.stringify({ id: request.id, success: true, data }) + '\n');
    } catch (error) {
      process.stdout.write(JSON.stringify({ id: request?.id, success: false, error: error?.stack || String(error) }) + '\n');
    }
  }
}

main().catch((error) => { console.error(error?.stack || String(error)); process.exit(1); });
