export type JsonPrimitive = string | number | boolean | null;
export type JsonValue = JsonPrimitive | JsonValue[] | { [key: string]: JsonValue };
export type JsonSchema = Record<string, unknown>;

export type AgentHandler<TPayload = unknown, TEnv = Record<string, unknown>, TResult = unknown> = (
  context: AgentContext<TPayload, TEnv>,
) => Promise<TResult> | TResult;

export type AgentContext<TPayload = unknown, TEnv = Record<string, unknown>> = {
  id: string;
  payload: TPayload;
  env: TEnv;
  init(options?: AgentInit): Promise<Agent>;
};

export type AgentInit = {
  id?: string;
  model?: string;
  cwd?: string;
  instructions?: string;
  extensions?: string[];
  tools?: ToolDef[];
  toolMode?: "external" | "local" | "hybrid";
  sandbox?: "managed" | "local" | Sandbox;
};

export interface Agent {
  id: string;
  session(id?: string, options?: SessionOptions): Promise<Session>;
  sessions: {
    get(id?: string): Promise<Session>;
    create(id?: string): Promise<Session>;
    delete(id?: string): Promise<void>;
  };
  destroy(): Promise<void>;
}

export interface Session {
  id: string;
  prompt(text: string, options?: PromptOptions): Promise<PromptResponse>;
  step(text: string, options?: PromptOptions): Promise<Step>;
  advance(input: StepInput): Promise<Step>;
  skill(name: string, options?: SkillOptions): Promise<PromptResponse>;
  task(text: string, options?: TaskOptions): Promise<PromptResponse>;
  shell(command: string, options?: ShellOptions): Promise<ShellResult>;
  delete(): Promise<void>;
}

export type PromptResponse = {
  text: string;
  messages?: Message[];
  raw?: unknown;
};

export type Message = {
  role: "system" | "user" | "assistant" | "tool";
  content: string;
  name?: string;
  toolCallId?: string;
};

export type PromptOptions = Record<string, unknown>;
export type SessionOptions = Record<string, unknown>;
export type SkillOptions = Record<string, unknown>;
export type TaskOptions = Record<string, unknown>;
export type ShellOptions = ExecOptions;

export type Step = ModelRequestStep | ToolRequestStep | DoneStep | ErrorStep;

export type ModelRequestStep = {
  type: "model_request";
  sessionId: string;
  requestId: string;
  request: {
    model: string;
    system: string;
    messages: Message[];
    tools: ToolDef[];
  };
};

export type ToolRequestStep = {
  type: "tool_request";
  sessionId: string;
  requestId: string;
  request: {
    toolCallId: string;
    name: string;
    args: unknown;
    source: "builtin" | "custom" | "extension";
    extensionId?: string;
  };
};

export type DoneStep = {
  type: "done";
  sessionId: string;
  result: {
    text: string;
    messages: Message[];
  };
};

export type ErrorStep = {
  type: "error";
  sessionId?: string;
  requestId?: string;
  error: {
    message: string;
    code?: string;
    details?: unknown;
  };
};

export type StepInput =
  | { type: "model_response"; requestId: string; response: ModelResponse }
  | { type: "tool_result"; requestId: string; toolCallId: string; result: string; isError?: boolean }
  | { type: "abort"; reason?: string };

export type ModelResponse = {
  text?: string;
  content?: string;
  raw?: unknown;
  toolCalls?: Array<{ id: string; name: string; args: unknown }>;
};

export type ToolDef = {
  name: string;
  description: string;
  parameters: JsonSchema;
  source?: "builtin" | "custom" | "extension";
  execute?: (args: unknown, ctx: ToolContext) => Promise<string>;
  execution?: "external" | "local";
};

export type ToolContext = {
  sessionId: string;
  sandbox: Sandbox;
};

export interface Sandbox {
  exec(command: string, options?: ExecOptions): Promise<ShellResult>;
  readFile(path: string): Promise<string>;
  writeFile(path: string, content: string | Uint8Array): Promise<void>;
  stat(path: string): Promise<FileStat>;
  readdir(path: string): Promise<string[]>;
  exists(path: string): Promise<boolean>;
  mkdir(path: string, options?: { recursive?: boolean }): Promise<void>;
  rm(path: string, options?: { recursive?: boolean; force?: boolean }): Promise<void>;
  cwd: string;
  resolvePath(path: string): string;
  cleanup(): Promise<void>;
}

export type ExecOptions = {
  cwd?: string;
  env?: Record<string, string>;
  timeoutMs?: number;
};

export type ShellResult = {
  stdout: string;
  stderr: string;
  exitCode: number;
};

export type FileStat = {
  path: string;
  isFile: boolean;
  isDirectory: boolean;
  size: number;
  mtimeMs: number;
};
