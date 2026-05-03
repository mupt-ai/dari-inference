import type { AgentInit, ModelRequestStep, ModelResponse, PromptOptions, PromptResponse, Session, Step, ToolRequestStep } from "@mupt-ai/forge";

export interface Runner {
  createAgent(options: AgentInit): Promise<RunnerAgent>;
}

export interface RunnerAgent {
  id: string;
  getSession(id?: string): Promise<Session>;
  createSession(id?: string): Promise<Session>;
  deleteSession(id?: string): Promise<void>;
  destroy(): Promise<void>;
}

export interface ModelExecutor {
  call(step: ModelRequestStep): Promise<ModelResponse>;
}

export interface ToolExecutor {
  run(step: ToolRequestStep): Promise<string>;
}

export async function stepToPromptResponse(session: Session, first: Step, options?: PromptOptions): Promise<PromptResponse> {
  let step = first;
  while (step.type !== "done") {
    if (step.type === "error") throw new Error(step.error.message);
    if (step.type === "model_request") throw new Error("No model executor is configured for this runner");
    if (step.type === "tool_request") throw new Error(`No tool executor is configured for tool ${step.request.name}`);
  }
  return { text: step.result.text, messages: step.result.messages, raw: step };
}
