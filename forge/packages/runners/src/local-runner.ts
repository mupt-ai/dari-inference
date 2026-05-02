import type { Agent, AgentInit, PromptOptions, PromptResponse, Session, Step, StepInput } from "@mupt-ai/forge";
import { SteppablePiClient, type PiClient, type PiSession } from "@mupt-ai/forge-pi-client";
import { LocalSandbox, LocalToolExecutor } from "@mupt-ai/forge-tools";
import type { ModelExecutor, Runner, RunnerAgent } from "./interfaces.js";

export type LocalRunnerOptions = {
  piClient?: PiClient;
  modelExecutor?: ModelExecutor;
  cwd?: string;
};

export class LocalRunner implements Runner {
  constructor(private options: LocalRunnerOptions = {}) {}

  async createAgent(init: AgentInit): Promise<RunnerAgent> {
    return new LocalRunnerAgent(init.id ?? crypto.randomUUID(), init, this.options.piClient ?? new SteppablePiClient(), this.options.modelExecutor, this.options.cwd);
  }
}

class LocalRunnerAgent implements RunnerAgent {
  private sessions = new Map<string, LocalSession>();
  constructor(public id: string, private init: AgentInit, private piClient: PiClient, private modelExecutor?: ModelExecutor, private cwd?: string) {}

  async getSession(id = "default"): Promise<Session> { return this.sessions.get(id) ?? this.createSession(id); }
  async createSession(id: string = crypto.randomUUID()): Promise<Session> {
    const pi = await this.piClient.createSession({ ...this.init, sessionId: id });
    const sandbox = typeof this.init.sandbox === "object" ? this.init.sandbox : new LocalSandbox(this.init.cwd ?? this.cwd ?? process.cwd());
    const session = new LocalSession(id, pi, new LocalToolExecutor(sandbox, this.init.tools), this.modelExecutor);
    this.sessions.set(id, session);
    return session;
  }
  async deleteSession(id = "default"): Promise<void> { await this.sessions.get(id)?.delete(); this.sessions.delete(id); }
  async destroy(): Promise<void> { await Promise.all([...this.sessions.values()].map((s) => s.delete())); this.sessions.clear(); }
}

class LocalSession implements Session {
  constructor(public id: string, private pi: PiSession, private tools: LocalToolExecutor, private modelExecutor?: ModelExecutor) {}

  async prompt(text: string, options?: PromptOptions): Promise<PromptResponse> { return this.drive(await this.pi.prompt(text, options)); }
  step(text: string, options?: PromptOptions): Promise<Step> { return this.pi.prompt(text, options); }
  advance(input: StepInput): Promise<Step> { return this.pi.advance(input); }
  skill(name: string): Promise<PromptResponse> { return this.prompt(`Use skill: ${name}`); }
  task(text: string): Promise<PromptResponse> { return this.prompt(text); }
  async shell(command: string) { return { stdout: await this.tools.run("bash", { command }, this.id), stderr: "", exitCode: 0 }; }
  async delete(): Promise<void> { await this.pi.dispose(); }

  private async drive(step: Step): Promise<PromptResponse> {
    while (step.type !== "done") {
      if (step.type === "error") throw new Error(step.error.message);
      if (step.type === "model_request") {
        if (!this.modelExecutor) throw new Error("Local runner needs a modelExecutor to drive model_request steps");
        step = await this.pi.advance({ type: "model_response", requestId: step.requestId, response: await this.modelExecutor.call(step) });
      } else if (step.type === "tool_request") {
        const result = await this.tools.run(step.request.name, step.request.args, this.id);
        step = await this.pi.advance({ type: "tool_result", requestId: step.requestId, toolCallId: step.request.toolCallId, result });
      }
    }
    return { text: step.result.text, messages: step.result.messages, raw: step };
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
