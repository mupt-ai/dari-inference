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
  for (const custom of [...(config.managedCustomTools || []), ...(config.externalCustomTools || [])]) {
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

function managedSkillField(skill, snakeName, camelName) {
  return skill?.[snakeName] ?? skill?.[camelName];
}

function normalizeManagedSkill(skill) {
  const name = managedSkillField(skill, 'name', 'name');
  const description = managedSkillField(skill, 'description', 'description');
  const location = managedSkillField(skill, 'location', 'location');
  if (typeof name !== 'string' || !name || typeof location !== 'string' || !location) return undefined;
  return {
    name,
    description: typeof description === 'string' ? description : '',
    filePath: location,
    baseDir: managedSkillField(skill, 'base_dir', 'baseDir') || path.posix.dirname(location),
    disableModelInvocation: managedSkillField(skill, 'disable_model_invocation', 'disableModelInvocation') === true,
  };
}

function normalizeManagedSkills(skills) {
  if (!Array.isArray(skills)) return [];
  return skills.map(normalizeManagedSkill).filter(Boolean);
}

function escapeXml(value) {
  return String(value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&apos;');
}

function fallbackFormatSkillsForPrompt(skills) {
  const visibleSkills = skills.filter((skill) => !skill.disableModelInvocation);
  if (!visibleSkills.length) return '';
  const lines = [
    '\n\nThe following skills provide specialized instructions for specific tasks.',
    "Use the read tool to load a skill's file when the task matches its description.",
    'Skill locations are relative to the current working directory; pass them to the read tool exactly as shown. When a skill file references a relative path, resolve it against the skill directory (parent of SKILL.md / dirname of the path) and use a current-working-directory-relative path in tool commands.',
    '',
    '<available_skills>',
  ];
  for (const skill of visibleSkills) {
    lines.push('  <skill>');
    lines.push(`    <name>${escapeXml(skill.name)}</name>`);
    lines.push(`    <description>${escapeXml(skill.description || '')}</description>`);
    lines.push(`    <location>${escapeXml(skill.filePath)}</location>`);
    lines.push('  </skill>');
  }
  lines.push('</available_skills>');
  return lines.join('\n');
}

function formatManagedSkillsForPrompt(_pi, managedSkills) {
  const normalized = normalizeManagedSkills(managedSkills);
  if (!normalized.length) return '';
  return fallbackFormatSkillsForPrompt(normalized);
}

function buildManagedSystemPrompt(pi, config) {
  const parts = [config.systemPrompt, config.agentsMd].filter((part) => typeof part === 'string' && part.length > 0);
  const skillPrompt = formatManagedSkillsForPrompt(pi, config.managedSkills);
  if (skillPrompt) parts.push(skillPrompt.trimStart());
  return parts.join('\n\n');
}

async function buildResourceLoader(pi, config, cwd, agentDir, settingsManager) {
  const managedSkills = normalizeManagedSkills(config.managedSkills);
  if (!managedSkills.length || typeof pi?.DefaultResourceLoader !== 'function') return undefined;
  const locationsByName = new Map(managedSkills.map((skill) => [skill.name, skill]));
  const resourceLoader = new pi.DefaultResourceLoader({
    cwd,
    agentDir,
    settingsManager,
    additionalSkillPaths: managedSkills.map((skill) => skill.filePath),
    skillsOverride: (result) => ({
      diagnostics: result.diagnostics || [],
      skills: (result.skills || []).map((loaded) => {
        const managed = locationsByName.get(loaded.name);
        return managed ? { ...loaded, ...managed } : loaded;
      }),
    }),
  });
  await resourceLoader.reload();
  return resourceLoader;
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
  try { process.chdir(cwd); } catch {}
  const agentDir = path.join(cwd, '.pi', 'agent');
  const model = resolveModel(piAi, config);
  const settingsManager = pi.SettingsManager.inMemory();
  const resourceLoader = await buildResourceLoader(pi, config, cwd, agentDir, settingsManager);
  const authStorage = pi.AuthStorage.create();
  authStorage.setRuntimeApiKey(model.provider || 'openrouter', 'agent-host-external-provider');
  const extensionPaths = [config.extensionDirectory]
    .filter((candidate) => typeof candidate === 'string' && candidate.length > 0)
    .filter((candidate) => fs.existsSync(candidate));
  if (extensionPaths.length && typeof settingsManager.setProjectExtensionPaths === 'function') {
    settingsManager.setProjectExtensionPaths(extensionPaths);
  }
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
      ...(config.managedCustomTools || []).map((t) => t.name),
      ...(config.externalCustomTools || []).map((t) => t.name),
    ],
    customTools: buildTools(config),
  });
  const session = runtime.session;
  session.agent.providerExecution = 'external';
  session.agent.state.systemPrompt = buildManagedSystemPrompt(pi, config);
  session.agent.state.tools = session.agent.state.tools.map((t) => ({ ...t, executionOwner: 'host' }));
  if (typeof session.bindExtensions === 'function') await session.bindExtensions({});

  await pi.runSteppableRpcMode(runtime);
}

if (require.main === module) {
  main().catch((error) => { console.error(error?.stack || String(error)); process.exit(1); });
}

module.exports = {
  buildManagedSystemPrompt,
  fallbackFormatSkillsForPrompt,
  formatManagedSkillsForPrompt,
  normalizeManagedSkills,
};
