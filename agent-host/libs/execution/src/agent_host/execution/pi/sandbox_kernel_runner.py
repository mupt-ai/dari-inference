"""Sandbox-side JavaScript runner for native PI stepped execution."""

from __future__ import annotations

PI_SANDBOX_KERNEL_RUNNER = r"""#!/usr/bin/env node
const fs = require("node:fs");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { createRequire } = require("node:module");

const SNAPSHOT_SCHEMA_VERSION = 1;
const OPENAI_COMPATIBLE_PROVIDER = "openai";
const OPENAI_COMPATIBLE_API = "openai-responses";
const AGENT_HOST_MANAGED_CWD = process.env.DARI_SANDBOX_WORKSPACE_ROOT || "/workspace";
const MANAGED_SOURCE_BUNDLE_ROOT = ".dari/agent-resources/source-bundle";
const AGENT_HOST_INTRO =
  "You are an expert AI agent running inside Agent Host, a managed agent runtime. " +
  "You help the user by reading files, running commands, editing code, and writing new files.";
const BASE_GUIDELINES = [
  "Treat managed resource files as immutable version-owned inputs and use the workspace for mutable task state.",
  "Be concise in your responses.",
  "Show file paths clearly when working with files.",
];

async function main() {
  const input = JSON.parse(fs.readFileSync(0, "utf-8"));
  const module = await loadPiModule();
  if (input.operation === "initialize") {
    const result = await initialize(module, input.request, input.snapshot ?? null);
    writeOutput(result);
    return;
  }
  if (input.operation === "step") {
    const result = await step(module, input.command, input.snapshot);
    writeOutput(result);
    return;
  }
  throw new Error(`Unsupported PI sandbox operation ${JSON.stringify(input.operation)}.`);
}

async function loadPiModule() {
  const specifier = process.env.DARI_PI_SDK_IMPORT || "@mupt-ai/pi-coding-agent";
  if (specifier.startsWith("/") || specifier.startsWith(".")) {
    const resolved = path.resolve(specifier);
    const modulePath = fs.existsSync(path.join(resolved, "dist", "index.js"))
      ? path.join(resolved, "dist", "index.js")
      : resolved;
    return import(pathToFileURL(modulePath).href);
  }
  return import(specifier);
}

function writeOutput(payload) {
  process.stdout.write(JSON.stringify(payload));
}

async function initialize(module, request, existingSnapshot) {
  let environment = existingSnapshot?.environment;
  let sessionLog = existingSnapshot?.sessionLog;
  if (!environment || !sessionLog) {
    environment = buildBootstrapEnvironmentInput(module, request);
    applyManifestLlmConfig(module, environment, request.llm_config_json);
    const manager = module.SessionManager.inMemory(environment.cwd);
    manager.newSession({ id: request.session_id });
    sessionLog = manager.toSnapshot();
  }

  const runtime = await createSessionRuntime(module, environment, sessionLog);
  const prompt = buildInitialWorkflowInput(request.message_parts ?? []);
  const workflowState = await module.initializeSessionLoopState(prompt, runtime, {
    expandPromptTemplates: false,
    source: "api",
  });
  return {
    initialized: { next_command_json: { type: "prepare_prompt" } },
    snapshot: {
      environment,
      sessionLog,
      workflowState,
      schemaVersion: SNAPSHOT_SCHEMA_VERSION,
    },
  };
}

async function step(module, command, snapshot) {
  const runtime = await createSessionRuntime(module, snapshot.environment, snapshot.sessionLog);
  const result = await module.stepSessionLoop(snapshot.workflowState, command, runtime);
  return {
    result,
    snapshot: {
      environment: snapshot.environment,
      sessionLog: result.sessionLog ?? runtime.session.sessionManager.toSnapshot(),
      workflowState: result.state,
      schemaVersion: SNAPSHOT_SCHEMA_VERSION,
      lastTerminalMessages: Array.isArray(result.terminalMessages) && result.terminalMessages.length > 0
        ? result.terminalMessages
        : snapshot.lastTerminalMessages,
    },
  };
}

async function createSessionRuntime(module, environment, sessionLog) {
  const sessionManager = module.SessionManager.fromSnapshot(sessionLog);
  const customTools = buildHostExecutedCustomToolDefinitions(environment.customTools);
  const authStorage = module.AuthStorage.inMemory();
  const sourceBundleRoot = path.join(environment.cwd ?? AGENT_HOST_MANAGED_CWD, MANAGED_SOURCE_BUNDLE_ROOT);
  const resourceLoader = buildResourceLoader(module, environment, sourceBundleRoot);
  if (typeof resourceLoader.reload === "function") {
    await resourceLoader.reload();
  }
  const runtime = await module.createAgentSession({
    cwd: environment.cwd,
    sessionManager,
    settingsManager: module.SettingsManager.inMemory(),
    authStorage,
    modelRegistry: module.ModelRegistry.inMemory(authStorage),
    resourceLoader,
    model: environment.model,
    customTools,
  });
  setManagedActiveTools(runtime.session, environment, customTools);
  runtime.session.agent.providerExecution = "external";
  const systemPrompt = buildSystemPrompt(environment);
  if (systemPrompt) {
    runtime.session.agent.state.systemPrompt = systemPrompt;
  }
  return runtime;
}

function setManagedActiveTools(session, environment, customTools) {
  const managedBuiltins = new Set(environment.builtinTools ?? []);
  const builtinNames = new Set(["read", "bash", "edit", "write", "grep", "find", "ls"]);
  const customToolNames = new Set(customTools.map((tool) => tool.name));
  const allTools = typeof session.getAllTools === "function" ? session.getAllTools() : [];
  const activeNames = allTools
    .map((tool) => tool.name)
    .filter((name) => customToolNames.has(name) || !builtinNames.has(name) || managedBuiltins.has(name));
  if (typeof session.setActiveToolsByName === "function") {
    session.setActiveToolsByName(activeNames);
  }
}

function buildResourceLoader(module, environment, sourceBundleRoot) {
  if (typeof module.DefaultResourceLoader === "function") {
    return new module.DefaultResourceLoader({
      cwd: sourceBundleRoot,
      agentDir: path.join(environment.cwd ?? AGENT_HOST_MANAGED_CWD, ".pi", "agent"),
      systemPrompt: environment.systemPrompt,
      appendSystemPrompt: environment.appendSystemPrompt ?? [],
      additionalExtensionPaths: [path.join(environment.cwd ?? AGENT_HOST_MANAGED_CWD, ".pi", "extensions")],
      skillsOverride: (base) => ({
        skills: [...base.skills, ...buildManagedSkills(environment.skills)],
        diagnostics: base.diagnostics,
      }),
      agentsFilesOverride: (base) => ({
        agentsFiles: [...base.agentsFiles, ...(environment.agentsFiles ?? [])],
      }),
    });
  }
  return buildManagedResourceLoader(module, environment);
}

function buildManagedResourceLoader(module, environment) {
  return {
    getExtensions: () => ({ extensions: [], errors: [], runtime: module.createExtensionRuntime() }),
    getSkills: () => ({ skills: buildManagedSkills(environment.skills), diagnostics: [] }),
    getPrompts: () => ({ prompts: [], diagnostics: [] }),
    getThemes: () => ({ themes: [], diagnostics: [] }),
    getAgentsFiles: () => ({ agentsFiles: environment.agentsFiles ?? [] }),
    getSystemPrompt: () => environment.systemPrompt,
    getAppendSystemPrompt: () => environment.appendSystemPrompt ?? [],
    extendResources: () => undefined,
    reload: async () => undefined,
  };
}

function buildManagedSkills(skills) {
  return (skills ?? []).map((skill) => ({
    name: skill.name,
    description: skill.description,
    filePath: skill.location,
    baseDir: skill.baseDir,
    disableModelInvocation: skill.disableModelInvocation ?? false,
    sourceInfo: { source: "agent-host", path: skill.location },
  }));
}

function buildHostExecutedCustomToolDefinitions(customTools) {
  return (customTools ?? []).map((tool) => ({
    name: tool.name,
    label: tool.label ?? tool.name,
    description: tool.description,
    parameters: tool.parameters ?? {},
    executionMode: "sequential",
    executionOwner: "host",
    execute: async () => {
      throw new Error("Agent Host custom tools must be executed by the host activity.");
    },
  }));
}

function buildBootstrapEnvironmentInput(module, request) {
  const configPayload = buildManagedRuntimeConfigPayload(request.version_runtime_metadata_json ?? null);
  const defaultModel = module.getModel
    ? module.getModel("openai", "gpt-5.4")
    : undefined;
  const manifestPrompt = configPayload.systemPrompt?.trim();
  return {
    systemPrompt: buildAgentHostBaseSystemPrompt(configPayload.toolProfile.builtinTools),
    appendSystemPrompt: manifestPrompt && manifestPrompt.length > 0 ? [manifestPrompt] : undefined,
    builtinTools: configPayload.toolProfile.builtinTools,
    customTools: (request.managed_custom_tools ?? []).map((tool) => ({
      name: tool.name,
      label: tool.name,
      description: tool.description,
      parameters: tool.input_schema_json,
    })),
    skills: (request.managed_skills ?? []).map((skill) => ({
      name: skill.name,
      description: skill.description,
      location: skill.location,
      baseDir: skill.base_dir,
      content: skill.content,
      disableModelInvocation: skill.disable_model_invocation ?? false,
    })),
    agentsFiles: configPayload.agentsMd ? [{ path: "AGENTS.md", content: configPayload.agentsMd }] : [],
    cwd: AGENT_HOST_MANAGED_CWD,
    model: defaultModel ?? { provider: "openai", id: "gpt-5.4", api: "openai-responses", input: ["text"] },
  };
}

function buildManagedRuntimeConfigPayload(metadata) {
  const managedResources = metadata?.agent_host?.managed_resources ?? {};
  return {
    systemPrompt: managedResources.system_prompt,
    agentsMd: managedResources.agents_md,
    toolProfile: {
      builtinTools: managedResources.tool_profile?.builtin_tools ?? ["read", "bash", "edit", "write"],
    },
  };
}

function applyManifestLlmConfig(module, environment, llmConfig) {
  if (!llmConfig) return;
  const currentModel = environment.model && typeof environment.model === "object" ? environment.model : {};
  const resolvedModel = module.getModel ? module.getModel(OPENAI_COMPATIBLE_PROVIDER, llmConfig.model) : undefined;
  environment.model = {
    ...(resolvedModel ? { ...resolvedModel } : currentModel),
    input: resolvedModel?.input ?? (currentModel.id === llmConfig.model && Array.isArray(currentModel.input) ? currentModel.input : ["text"]),
    provider: OPENAI_COMPATIBLE_PROVIDER,
    api: OPENAI_COMPATIBLE_API,
    id: llmConfig.model,
    baseUrl: llmConfig.base_url,
  };
}

function buildInitialWorkflowInput(messageParts) {
  const content = [];
  for (const part of messageParts) {
    if (part.type === "text") {
      if (part.text && part.text.length > 0) content.push({ type: "text", text: part.text });
    } else if (part.type === "file") {
      content.push({ type: "text", text: renderAttachmentReference(part, "file") });
    } else if (part.type === "image") {
      content.push({ type: "text", text: renderAttachmentReference(part, "image") });
      content.push({ type: "image", mimeType: part.mimeType, bucket: part.bucket, storageKey: part.storage_key, fileId: part.file_id });
    }
  }
  if (content.length === 0) content.push({ type: "text", text: "" });
  return [{ role: "user", content }];
}

function renderAttachmentReference(part, kind) {
  const lines = [
    kind === "image" ? "Attached image available in the workspace." : "Attached file available in the workspace.",
    `file_id: ${part.file_id}`,
    `filename: ${part.filename}`,
    `workspace_path: ${part.workspace_path}`,
  ];
  if (part.content_type) lines.push(`content_type: ${part.content_type}`);
  if (typeof part.size_bytes === "number") lines.push(`size_bytes: ${part.size_bytes}`);
  if (kind === "image") lines.push("This image is also included as native image input.");
  return lines.join("\n");
}

function buildSystemPrompt(environment) {
  const promptParts = [environment.systemPrompt, ...(environment.appendSystemPrompt ?? [])]
    .filter((part) => typeof part === "string" && part.trim().length > 0);
  const basePrompt = promptParts.length > 0 ? promptParts.join("\n\n") : undefined;
  const skillsPrompt = buildSkillsPrompt(environment.skills);
  if (!basePrompt) return skillsPrompt;
  return skillsPrompt ? `${basePrompt}${skillsPrompt}` : basePrompt;
}

function buildSkillsPrompt(skills) {
  const visibleSkills = (skills ?? []).filter((skill) => skill.disableModelInvocation !== true);
  if (visibleSkills.length === 0) return undefined;
  const lines = [
    "\n\nThe following skills provide specialized instructions for specific tasks.",
    "Use the read tool to load a skill's file when the task matches its description.",
    "When a skill file references a relative path, resolve it against the skill directory (parent of SKILL.md / dirname of the path) and use that absolute path in tool commands.",
    "",
    "<available_skills>",
  ];
  for (const skill of visibleSkills) {
    lines.push("  <skill>");
    lines.push(`    <name>${escapeXml(String(skill.name ?? ""))}</name>`);
    lines.push(`    <description>${escapeXml(String(skill.description ?? ""))}</description>`);
    lines.push(`    <location>${escapeXml(String(skill.location ?? ""))}</location>`);
    lines.push("  </skill>");
  }
  lines.push("</available_skills>");
  return lines.join("\n");
}

function buildAgentHostBaseSystemPrompt(builtinTools) {
  const toolLines = [];
  for (const name of builtinTools) {
    const snippet = getBuiltinToolSnippet(name);
    if (snippet) toolLines.push(`- ${name}: ${snippet}`);
  }
  const toolsList = toolLines.length > 0 ? toolLines.join("\n") : "(none)";
  const guidelines = buildToolAwareGuidelines(builtinTools);
  return `${AGENT_HOST_INTRO}\n\nAvailable tools:\n${toolsList}\n\nIn addition to the tools above, you may have access to other custom tools depending on the project.\n\nGuidelines:\n${guidelines.map((g) => `- ${g}`).join("\n")}`;
}

function getBuiltinToolSnippet(name) {
  return {
    read: "Read file contents",
    bash: "Execute shell commands",
    edit: "Edit files using exact text replacement",
    write: "Create or overwrite files",
    grep: "Search file contents",
    find: "Find files by name or path",
    ls: "List directory contents",
  }[name];
}

function buildToolAwareGuidelines(tools) {
  const guidelines = [];
  const seen = new Set();
  const add = (line) => {
    if (!seen.has(line)) {
      seen.add(line);
      guidelines.push(line);
    }
  };
  const has = (name) => tools.includes(name);
  if (has("bash") && !has("grep") && !has("find") && !has("ls")) add("Use bash for file operations like ls, rg, find.");
  else if (has("bash") && (has("grep") || has("find") || has("ls"))) add("Prefer grep/find/ls tools over bash for file exploration (faster, respects .gitignore).");
  for (const line of BASE_GUIDELINES) add(line);
  return guidelines;
}

function escapeXml(value) {
  return value.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/\"/g, "&quot;").replace(/'/g, "&apos;");
}

main().catch((error) => {
  console.error(error?.stack ?? String(error));
  process.exitCode = 1;
});
"""
