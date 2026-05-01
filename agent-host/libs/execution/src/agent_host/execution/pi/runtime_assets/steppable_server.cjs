const { pathToFileURL } = require('node:url');
const path = require('node:path');
const fs = require('node:fs');

const BAKED_PI_SDK_IMPORT = '/opt/dari-pi-sdk/node_modules/@mupt-ai/pi-coding-agent';

async function importPi() {
  const modulePath = fs.existsSync(path.join(BAKED_PI_SDK_IMPORT, 'dist', 'index.js'))
    ? path.join(BAKED_PI_SDK_IMPORT, 'dist', 'index.js')
    : BAKED_PI_SDK_IMPORT;
  return await import(pathToFileURL(modulePath).href);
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
