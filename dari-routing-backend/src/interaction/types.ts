import type { HardCapability, ReasoningEffort } from "@dari/router-core";

export type SourceProtocol = "anthropic_messages" | "openai_chat" | "openai_responses";

export type InteractionResponseFormat =
  | { type: "text" }
  | { type: "json_object" }
  | {
      type: "json_schema";
      name: string;
      schema: Record<string, unknown>;
      strict?: boolean;
      description?: string;
    };

export type ProviderIdentity = {
  provider: string;
  api: string;
  model: string;
};

export type ProviderContinuationState =
  | {
      kind: "openai_reasoning";
      source: ProviderIdentity;
      encryptedContent: string;
      providerItemId?: string;
      hostedToolCallIds?: string[];
      hostedToolCallOffsets?: number[];
    }
  | {
      kind: "anthropic_thinking";
      source: ProviderIdentity;
      thinking: string;
      signature: string;
    }
  | {
      kind: "anthropic_redacted_thinking";
      source: ProviderIdentity;
      data: string;
    };

export type InteractionText = {
  type: "text";
  text: string;
  annotations?: Array<Record<string, unknown>>;
};

export type InteractionImage = {
  type: "image";
  url: string;
  detail?: "auto" | "low" | "high" | "original";
};

export type InteractionToolReference = {
  type: "tool_reference";
  toolName: string;
};

export type InteractionContent = InteractionText | InteractionImage | InteractionToolReference;

export type InteractionMessage = {
  type: "message";
  id?: string;
  role: "system" | "developer" | "user" | "assistant";
  content: InteractionContent[];
  contentShape: "string" | "parts" | "null" | "absent";
  phase?: "commentary" | "final_answer";
  source?: ProviderIdentity;
};

export type InteractionReasoning = {
  type: "reasoning";
  id?: string;
  summary: string[];
  content: string[];
  source?: ProviderIdentity;
  continuation?: ProviderContinuationState;
};

export type ToolKind = "function" | "custom";

export type InteractionToolCall = {
  type: "tool_call";
  id?: string;
  callId: string;
  kind: ToolKind;
  name: string;
  namespace?: string;
  input?: string | Record<string, unknown>;
  status?: "in_progress" | "completed" | "incomplete";
};

export type InteractionToolResult = {
  type: "tool_result";
  id?: string;
  callId: string;
  kind: ToolKind;
  name?: string;
  output: string | InteractionContent[] | null;
  outputShape: "string" | "parts" | "null" | "absent";
  isError?: boolean;
  loadedTools?: string[];
};

export type InteractionHostedToolCall = {
  type: "hosted_tool_call";
  id: string;
  tool: "web_search" | "server_tool_use" | "tool_search";
  providerType: "web_search_call" | "server_tool_use" | "tool_search_result";
  status?: "in_progress" | "searching" | "completed" | "incomplete" | "failed";
  payload: Record<string, unknown>;
  source?: ProviderIdentity;
  serverToolUseId?: string;
  serverToolName?: string;
  serverToolInput?: Record<string, unknown>;
  serverToolResult?: InteractionToolReference[];
};

export type InteractionItem =
  | InteractionMessage
  | InteractionReasoning
  | InteractionToolCall
  | InteractionToolResult
  | InteractionHostedToolCall;

export type InteractionOutputItem =
  | InteractionMessage
  | InteractionReasoning
  | InteractionToolCall
  | InteractionHostedToolCall;

export type ServerToolKind =
  | "tool_search_tool_20250919"
  | "tool_search_tool_regex_20250919"
  | "tool_search_tool_regex"
  | "tool_search_tool_regex_20251119"
  | "tool_search_tool_bm25"
  | "tool_search_tool_bm25_20251119";

export type FunctionTool = {
  kind: "function";
  name: string;
  namespace?: string;
  description?: string;
  parameters?: Record<string, unknown>;
  strict?: boolean;
  deferLoading?: boolean;
};

export type CustomTool = {
  kind: "custom";
  name: string;
  namespace?: string;
  description?: string;
  format?: Record<string, unknown>;
};

export type HostedTool = {
  kind: "hosted";
  type: "web_search" | "web_search_preview";
  config: Record<string, unknown>;
};

export type ServerTool = {
  kind: "server_tool";
  name: string;
  type: ServerToolKind;
  description?: string;
};

export type InteractionTool = FunctionTool | CustomTool | HostedTool | ServerTool;

export type InteractionToolChoice =
  | "none"
  | "auto"
  | "required"
  | "any"
  | {
      kind: ToolKind;
      name: string;
      namespace?: string;
    }
  | {
      kind: "hosted";
      type: HostedTool["type"];
    };

export type GenerationControls = {
  temperature?: number;
  topP?: number;
  maxOutputTokens?: number;
  stop?: string | string[];
};

export type ReasoningControls = {
  effort?: ReasoningEffort;
  enabled?: boolean;
  budgetTokens?: number;
};

export type InteractionRequest = {
  sourceProtocol: SourceProtocol;
  model?: string;
  instructions?: string;
  items: InteractionItem[];
  tools: InteractionTool[];
  toolChoice?: InteractionToolChoice;
  parallelToolCalls?: boolean;
  generation: GenerationControls;
  reasoning?: ReasoningControls;
  responseFormat?: InteractionResponseFormat;
  promptCacheKey?: string;
  stream: boolean;
  metadata?: Record<string, unknown>;
  user?: string;
};

export type InteractionUsage = {
  input: number;
  output: number;
  cacheRead: number;
  cacheWrite: number;
  totalTokens: number;
  cost: {
    input: number;
    output: number;
    cacheRead: number;
    cacheWrite: number;
    total: number;
  };
};

export type InteractionOutput = {
  responseId?: string;
  createdAtMs: number;
  source: ProviderIdentity;
  items: InteractionOutputItem[];
  usage: InteractionUsage;
  stopReason: "stop" | "length" | "tool_use" | "error" | "aborted";
  errorMessage?: string;
};
