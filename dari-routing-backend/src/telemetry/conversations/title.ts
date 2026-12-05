import { isRecord } from "@mupt-ai/dari-router/policy-engine";

import { isBackgroundRequest, type InteractionRequest } from "@mupt-ai/dari-gateway/interaction/types";
import type { ConversationTitleGeneration } from "../../store/conversation_titles";
import { trackBackgroundTelemetry } from "@mupt-ai/dari-gateway/telemetry/background";
import { completeInteractionModel } from "@mupt-ai/dari-gateway/providers/pi";
import type { HarnessConversationIdentity } from "@mupt-ai/dari-gateway/runtime/harness_identity/index";
import {
  conversationTitleEvidence,
  sanitizeConversationTitle,
  TITLE_MAX_GRAPHEMES,
  type ConversationTitleCandidate,
  type ConversationTitleContext,
} from "./title_context";
import { CONVERSATION_TITLE_SYSTEM_PROMPT } from "./title_prompt";

const TITLE_GENERATION_ATTEMPTS = 2;
const TITLE_GENERATION_TIMEOUT_MS = 10_000;
const TITLE_SOURCE_PROTOCOLS = new Set<InteractionRequest["sourceProtocol"]>([
  "openai_chat",
  "openai_responses",
  "anthropic_messages",
  "gemini_generate_content",
]);

export type ConversationTitleTask = {
  trigger: ConversationTitleCandidate["trigger"];
  context: ConversationTitleContext;
};

/** Title work is decided and stored in the request log. */
type ConversationTitleDependencies = {
  /** The title the request's conversation still wants, if any. */
  eligible(requestRecordId: string, trigger: ConversationTitleTask["trigger"]): Promise<ConversationTitleGeneration | null>;
  /** Stores the title unless the conversation no longer wants it. */
  report(requestRecordId: string, title: string): Promise<boolean>;
  completeModel?: typeof completeInteractionModel;
  /** Per model call; tests shorten it. */
  timeoutMs?: number;
};

type ConversationTitleFailure =
  | "missing_api_key"
  | "eligibility_error"
  | "provider_error"
  | "invalid_structured_output"
  | "ingest_error"
  | "not_stored";

const TITLE_SCHEMA = {
  type: "object",
  properties: {
    title: { type: "string", minLength: 1, maxLength: TITLE_MAX_GRAPHEMES },
  },
  required: ["title"],
  additionalProperties: false,
} as const;

async function generateConversationTitleFromContext(
  context: ConversationTitleContext,
  completeModel: typeof completeInteractionModel,
  timeoutMs: number,
): Promise<string | null> {
  const apiKey = process.env.DARI_ROUTING_SELECTOR_API_KEY;
  if (!apiKey) {
    logConversationTitleFailure("missing_api_key");
    return null;
  }
  const model = conversationTitleModel();

  let failure: Extract<
    ConversationTitleFailure,
    "provider_error" | "invalid_structured_output"
  > = "provider_error";
  for (let attempt = 0; attempt < TITLE_GENERATION_ATTEMPTS; attempt += 1) {
    try {
      const completion = await withDeadline(
        (signal) =>
          completeModel({
            model,
            request: titleRequest(context),
            apiKey,
            selectedReasoningEffort: "off",
            timeoutMs,
            signal,
          }),
        timeoutMs,
      );
      if (
        completion.message.stopReason === "error" ||
        completion.message.stopReason === "aborted"
      ) {
        failure = "provider_error";
        continue;
      }
      const title = parseConversationTitle(assistantText(completion.message));
      if (title !== null) return title;
      failure = "invalid_structured_output";
    } catch {
      failure = "provider_error";
    }
  }
  logConversationTitleFailure(failure);
  return null;
}

export function conversationTitleTaskForRequest(args: {
  interaction: InteractionRequest;
  isNewConversation: boolean;
  zdr: boolean;
  harnessConversationIdentity?: HarnessConversationIdentity;
}): ConversationTitleTask | null {
  if (
    args.zdr ||
    isBackgroundRequest(args.interaction) ||
    !TITLE_SOURCE_PROTOCOLS.has(args.interaction.sourceProtocol) ||
    args.interaction.requestPurpose === "memory_extraction"
  ) {
    return null;
  }
  const evidence = conversationTitleEvidence({
    interaction: args.interaction,
    isNewConversation: args.isNewConversation,
    harnessConversationIdentity: args.harnessConversationIdentity,
  });
  return evidence === null
    ? null
    : { trigger: evidence.candidate.trigger, context: evidence.context };
}

/**
 * Titles a stored request in the background: logged, never thrown, and
 * drained at shutdown with the rest of the telemetry.
 */
export function trackConversationTitle(
  requestRecordId: string,
  task: ConversationTitleTask,
  dependencies: ConversationTitleDependencies,
): void {
  trackBackgroundTelemetry(
    processConversationTitleTask(requestRecordId, task, dependencies).catch(() => {
      console.error("conversation title report failed");
    }),
  );
}

export async function processConversationTitleTask(
  requestRecordId: string,
  task: ConversationTitleTask,
  dependencies: ConversationTitleDependencies,
): Promise<void> {
  let generation: ConversationTitleGeneration | null;
  try {
    generation = await dependencies.eligible(requestRecordId, task.trigger);
  } catch {
    logConversationTitleFailure("eligibility_error");
    return;
  }
  if (generation === null) return;

  const title = await generateConversationTitleFromContext(
    task.context,
    dependencies.completeModel ?? completeInteractionModel,
    dependencies.timeoutMs ?? TITLE_GENERATION_TIMEOUT_MS,
  );
  if (title === null) return;
  try {
    if (!(await dependencies.report(requestRecordId, title))) {
      logConversationTitleFailure("not_stored");
    }
  } catch {
    // The typed log intentionally excludes request content and IDs.
    logConversationTitleFailure("ingest_error");
  }
}

/**
 * Runs `start` with a signal that aborts at the deadline, and settles at the
 * deadline even when the provider client ignores the signal, so a hung
 * provider call fails loudly instead of leaving the title task pending.
 */
async function withDeadline<T>(start: (signal: AbortSignal) => Promise<T>, ms: number): Promise<T> {
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  const deadline = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      controller.abort();
      reject(new Error("conversation title model call timed out"));
    }, ms);
  });
  try {
    return await Promise.race([start(controller.signal), deadline]);
  } finally {
    clearTimeout(timer);
  }
}

function conversationTitleModel(): string {
  const model = process.env.DARI_CONVERSATION_TITLE_MODEL?.trim();
  if (!model) {
    throw new Error("DARI_CONVERSATION_TITLE_MODEL is required.");
  }
  return model;
}

function titleRequest(context: ConversationTitleContext): InteractionRequest {
  return {
    sourceProtocol: "openai_chat",
    instructions: CONVERSATION_TITLE_SYSTEM_PROMPT,
    items: [
      {
        type: "message",
        role: "user",
        content: [
          {
            type: "text",
            text: JSON.stringify({ excerpts: context }),
          },
        ],
        contentShape: "string",
      },
    ],
    tools: [],
    generation: { maxOutputTokens: 64 },
    responseFormat: {
      type: "json_schema",
      name: "conversation_title",
      description: "A concise task title for one routed conversation.",
      schema: TITLE_SCHEMA,
      strict: true,
    },
    stream: false,
  };
}

function parseConversationTitle(text: string): string | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    return null;
  }
  if (
    !isRecord(parsed) ||
    Object.keys(parsed).some((key) => key !== "title") ||
    typeof parsed.title !== "string"
  ) {
    return null;
  }
  return sanitizeConversationTitle(parsed.title);
}

function assistantText(message: Record<string, unknown>): string {
  if (!Array.isArray(message.content)) return "";
  return message.content
    .flatMap((item) =>
      isRecord(item) && item.type === "text" && typeof item.text === "string"
        ? [item.text]
        : [],
    )
    .join("");
}

function logConversationTitleFailure(category: ConversationTitleFailure): void {
  console.error(`conversation title generation failed: ${category}`);
}
