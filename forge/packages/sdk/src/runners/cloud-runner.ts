import type { AgentInit, PromptOptions, PromptResponse, Session, ShellOptions, ShellResult, Step, StepInput } from "@mupt-ai/forge";
import type { Runner, RunnerAgent } from "./interfaces.js";

export type CloudRunnerOptions = { apiUrl: string; token?: string };

export class CloudRunner implements Runner {
  constructor(private options: CloudRunnerOptions) {}
  async createAgent(init: AgentInit): Promise<RunnerAgent> { return new HttpRunnerAgent(this.options, init); }
}

export class SelfHostedRunner extends CloudRunner {}

class HttpRunnerAgent implements RunnerAgent {
  id: string;
  constructor(private options: CloudRunnerOptions, private init: AgentInit) { this.id = init.id ?? crypto.randomUUID(); }
  async getSession(id = "default"): Promise<Session> { return new HttpSession(this.options, this.id, id); }
  async createSession(id = crypto.randomUUID()): Promise<Session> { return new HttpSession(this.options, this.id, id); }
  async deleteSession(id = "default"): Promise<void> { await request(this.options, `/agents/${this.id}/sessions/${id}`, { method: "DELETE" }); }
  async destroy(): Promise<void> {}
}

class HttpSession implements Session {
  constructor(private options: CloudRunnerOptions, private agentId: string, public id: string) {}
  prompt(text: string, options?: PromptOptions): Promise<PromptResponse> { return request(this.options, `/agents/${this.agentId}/sessions/${this.id}/prompt`, { method: "POST", body: { text, options } }); }
  step(text: string, options?: PromptOptions): Promise<Step> { return request(this.options, `/agents/${this.agentId}/sessions/${this.id}/step`, { method: "POST", body: { text, options } }); }
  advance(input: StepInput): Promise<Step> { return request(this.options, `/agents/${this.agentId}/sessions/${this.id}/advance`, { method: "POST", body: input }); }
  skill(name: string): Promise<PromptResponse> { return this.prompt(`Use skill: ${name}`); }
  task(text: string): Promise<PromptResponse> { return this.prompt(text); }
  shell(command: string, options?: ShellOptions): Promise<ShellResult> { return request(this.options, `/agents/${this.agentId}/sessions/${this.id}/shell`, { method: "POST", body: { command, options } }); }
  async delete(): Promise<void> { await request(this.options, `/agents/${this.agentId}/sessions/${this.id}`, { method: "DELETE" }); }
}

async function request<T>(options: CloudRunnerOptions, path: string, init: { method: string; body?: unknown }): Promise<T> {
  const response = await fetch(new URL(path, options.apiUrl), {
    method: init.method,
    headers: { "content-type": "application/json", ...(options.token ? { authorization: `Bearer ${options.token}` } : {}) },
    body: init.body === undefined ? undefined : JSON.stringify(init.body),
  });
  if (!response.ok) throw new Error(`Forge backend request failed (${response.status}): ${await response.text()}`);
  return response.json() as Promise<T>;
}
