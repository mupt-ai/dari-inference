import type {
  ChatCompletionRequest,
  ResponseFormat,
} from "@mupt-ai/dari-router/policy-engine";

import { toolWireName } from "../../interaction/tool_identity";
import type {
  InteractionResponseFormat,
  InteractionTool,
  InteractionToolChoice,
} from "../../interaction/types";

export function interactionToolsToChat(
  tools: InteractionTool[],
): ChatCompletionRequest["tools"] {
  return tools.length > 0 ? tools.map(interactionToolToChat) : undefined;
}

export function interactionToolChoiceToChat(
  choice: InteractionToolChoice | undefined,
): ChatCompletionRequest["tool_choice"] {
  if (choice === undefined || typeof choice === "string") return choice;
  if (choice.kind === "hosted") {
    return { type: choice.type };
  }
  return {
    type: "function",
    function: { name: toolWireName(choice.namespace, choice.name) },
  };
}

export function interactionResponseFormatToChat(
  format: InteractionResponseFormat | undefined,
): ResponseFormat | undefined {
  if (format === undefined || format.type !== "json_schema") return format;
  const { type: _, ...jsonSchema } = format;
  return { type: "json_schema", json_schema: jsonSchema };
}

function interactionToolToChat(
  tool: InteractionTool,
): NonNullable<ChatCompletionRequest["tools"]>[number] {
  if (tool.kind === "hosted") {
    return { ...tool.config };
  }
  if (tool.kind === "server_tool") {
    return {
      type: "function",
      function: {
        name: tool.name,
        description: tool.description ?? "",
      },
    };
  }
  return {
    type: "function",
    function: {
      name: toolWireName(tool.namespace, tool.name),
      ...(tool.description !== undefined
        ? { description: tool.description }
        : {}),
      ...(tool.kind === "custom"
        ? {
            parameters: {
              type: "object",
              properties: { input: { type: "string" } },
              required: ["input"],
              additionalProperties: false,
            },
          }
        : {
            ...(tool.parameters !== undefined
              ? { parameters: tool.parameters }
              : {}),
            ...(tool.strict !== undefined ? { strict: tool.strict } : {}),
          }),
    },
  };
}
