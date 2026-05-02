import type { AgentInit, PromptOptions, Step, StepInput } from "@mupt-ai/forge";

export type PiSessionOptions = AgentInit & { sessionId?: string };

export interface PiClient {
  createSession(options: PiSessionOptions): Promise<PiSession>;
}

export interface PiSession {
  id: string;
  prompt(text: string, options?: PromptOptions): Promise<Step>;
  advance(input: StepInput): Promise<Step>;
  snapshot(): Promise<unknown>;
  restore(snapshot: unknown): Promise<void>;
  dispose(): Promise<void>;
}
