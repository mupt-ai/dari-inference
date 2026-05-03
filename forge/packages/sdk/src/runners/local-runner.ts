import type { Agent, AgentInit, PromptOptions, PromptResponse, Sandbox, Session, ShellOptions, SkillOptions, Step, StepInput, TaskOptions } from "@mupt-ai/forge";
import { SandboxPiClient } from "@mupt-ai/forge/pi";
import type { RuntimeClient, RuntimeSession } from "@mupt-ai/forge/runtime-client";
import { LocalSandbox, LocalToolExecutor } from "@mupt-ai/forge/tools";
import type { ModelExecutor, Runner, RunnerAgent } from "./interfaces.js";

export type LocalRunnerOptions = {
  runtimeClient?: RuntimeClient;
  modelExecutor?: ModelExecutor;
  cwd?: string;
};

export class LocalRunner implements Runner {
  constructor(private options: LocalRunnerOptions = {}) {}

  async createAgent(init: AgentInit): Promise<RunnerAgent> {
    return new LocalRunnerAgent(init.id ?? crypto.randomUUID(), init, this.options.runtimeClient, this.options.modelExecutor, this.options.cwd);
  }
}

class LocalRunnerAgent implements RunnerAgent {
  private sessions = new Map<string, LocalSession>();
  constructor(public id: string, private init: AgentInit, private runtimeClient?: RuntimeClient, private modelExecutor?: ModelExecutor, private cwd?: string) {}

  async getSession(id = "default"): Promise<Session> { return this.sessions.get(id) ?? this.createSession(id); }
  async createSession(id: string = crypto.randomUUID()): Promise<Session> {
    const sandbox = typeof this.init.sandbox === "object" ? this.init.sandbox : new LocalSandbox(this.init.cwd ?? this.cwd ?? process.cwd());
    const runtimeClient = this.runtimeClient ?? new SandboxPiClient(sandbox);
    const runtimeSession = await runtimeClient.createSession({ ...this.init, cwd: sandbox.cwd, instructions: await buildInstructionsWithSkillSummaries(sandbox, this.init.instructions), sessionId: id });
    const session = new LocalSession(id, runtimeSession, sandbox, new LocalToolExecutor(sandbox, this.init.tools), this.modelExecutor, (taskId) => this.createSession(taskId));
    this.sessions.set(id, session);
    return session;
  }
  async deleteSession(id = "default"): Promise<void> { await this.sessions.get(id)?.delete(); this.sessions.delete(id); }
  async destroy(): Promise<void> { await Promise.all([...this.sessions.values()].map((s) => s.delete())); this.sessions.clear(); }
}

class LocalSession implements Session {
  constructor(
    public id: string,
    private runtimeSession: RuntimeSession,
    private sandbox: Sandbox,
    private tools: LocalToolExecutor,
    private modelExecutor?: ModelExecutor,
    private createTaskSession?: (id: string) => Promise<Session>,
  ) {}

  async prompt(text: string, options?: PromptOptions): Promise<PromptResponse> { return this.drive(await this.runtimeSession.prompt(text, options)); }
  step(text: string, options?: PromptOptions): Promise<Step> { return this.runtimeSession.prompt(text, options); }
  advance(input: StepInput): Promise<Step> { return this.runtimeSession.advance(input); }
  async skill(name: string, options?: SkillOptions): Promise<PromptResponse> {
    const skill = await loadSkill(this.sandbox, name);
    const prompt = buildSkillPrompt(skill.instructions, options?.args);
    return this.prompt(prompt, options);
  }
  async task(text: string, options?: TaskOptions): Promise<PromptResponse> {
    if (!this.createTaskSession) return this.prompt(text, options);
    const child = await this.createTaskSession(`task:${this.id}:${crypto.randomUUID()}`);
    try {
      return await child.prompt(text, options);
    } finally {
      await child.delete();
    }
  }
  async shell(command: string, options?: ShellOptions) { return this.sandbox.exec(command, options); }
  async delete(): Promise<void> { await this.runtimeSession.dispose(); }

  private async drive(step: Step): Promise<PromptResponse> {
    while (step.type !== "done") {
      if (step.type === "error") throw new Error(step.error.message);
      if (step.type === "model_request") {
        if (!this.modelExecutor) throw new Error("Local runner needs a modelExecutor to drive model_request steps");
        step = await this.runtimeSession.advance({ type: "model_response", requestId: step.requestId, response: await this.modelExecutor.call(step) });
      } else if (step.type === "tool_request") {
        const result = await this.tools.run(step.request.name, step.request.args, this.id);
        step = await this.runtimeSession.advance({ type: "tool_result", requestId: step.requestId, toolCallId: step.request.toolCallId, result });
      }
    }
    return { text: step.result.text, messages: step.result.messages, raw: step };
  }
}

type LoadedSkill = { name: string; description: string; instructions: string };

async function buildInstructionsWithSkillSummaries(sandbox: Sandbox, instructions = ""): Promise<string | undefined> {
  const skills = await discoverSkillMetadata(sandbox);
  if (skills.length === 0) return instructions || undefined;
  const summaries = ["Available Skills:", ...skills.map((skill) => `- ${skill.name}${skill.description ? ` - ${skill.description}` : ""}`)].join("\n");
  return [instructions.trim(), summaries].filter(Boolean).join("\n\n");
}

async function loadSkill(sandbox: Sandbox, name: string): Promise<LoadedSkill> {
  const candidates = skillPathCandidates(name);
  for (const candidate of candidates) {
    if (await sandbox.exists(candidate)) return parseSkill(name, await sandbox.readFile(candidate));
  }
  const available = await listAvailableSkills(sandbox);
  throw new Error(`Skill "${name}" not found. Available skills: ${available.join(", ") || "(none)"}. Expected .agents/skills/<name>/SKILL.md or a relative markdown path under .agents/skills/.`);
}

function skillPathCandidates(name: string): string[] {
  if (name.includes("/") || /\.(md|markdown)$/i.test(name)) return [`.agents/skills/${name}`];
  return [`.agents/skills/${name}/SKILL.md`];
}

function parseSkill(defaultName: string, content: string): LoadedSkill {
  const frontmatter = /^---\s*\n([\s\S]*?)\n---\s*\n([\s\S]*)$/.exec(content);
  if (!frontmatter) return { name: defaultName, description: "", instructions: content.trim() };
  const fields: Record<string, string> = Object.fromEntries(frontmatter[1].split(/\r?\n/).map((line) => /^([\w-]+):\s*(.*)$/.exec(line)).filter((match): match is RegExpExecArray => Boolean(match)).map((match) => [match[1], match[2].trim()]));
  return { name: fields.name || defaultName, description: fields.description || "", instructions: frontmatter[2].trim() };
}

function buildSkillPrompt(instructions: string, args: unknown): string {
  const parts = ["Follow these skill instructions:", instructions];
  if (args !== undefined) parts.push("Skill arguments:", JSON.stringify(args, null, 2));
  return parts.join("\n\n");
}

async function listAvailableSkills(sandbox: Sandbox): Promise<string[]> {
  return (await discoverSkillMetadata(sandbox)).map((skill) => skill.name);
}

async function discoverSkillMetadata(sandbox: Sandbox): Promise<Array<Pick<LoadedSkill, "name" | "description">>> {
  try {
    const entries = await sandbox.readdir(".agents/skills");
    const skills: Array<Pick<LoadedSkill, "name" | "description">> = [];
    for (const entry of entries) {
      const path = `.agents/skills/${entry}/SKILL.md`;
      if (!(await sandbox.exists(path))) continue;
      const skill = parseSkill(entry, await sandbox.readFile(path));
      skills.push({ name: skill.name, description: skill.description });
    }
    return skills;
  } catch {
    return [];
  }
}

export async function createForgeAgent(init: AgentInit, runner: Runner): Promise<Agent> {
  const agent = await runner.createAgent(init);
  return {
    id: agent.id,
    session: (id, options) => agent.getSession(id),
    sessions: { get: (id) => agent.getSession(id), create: (id) => agent.createSession(id), delete: (id) => agent.deleteSession(id) },
    destroy: () => agent.destroy(),
  };
}
