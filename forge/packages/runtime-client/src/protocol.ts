import type { AgentInit, PromptOptions, Step, StepInput } from "@mupt-ai/forge";

export type RuntimeSessionOptions = AgentInit & { sessionId?: string };

export interface RuntimeClient {
  createSession(options: RuntimeSessionOptions): Promise<RuntimeSession>;
}

export interface RuntimeSession {
  id: string;
  prompt(text: string, options?: PromptOptions): Promise<Step>;
  advance(input: StepInput): Promise<Step>;
  snapshot(): Promise<unknown>;
  restore(snapshot: unknown): Promise<void>;
  dispose(): Promise<void>;
}

