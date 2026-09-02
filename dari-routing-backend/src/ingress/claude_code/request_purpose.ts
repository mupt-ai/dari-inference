import { isRecord } from "@mupt-ai/dari-router/policy-engine";

import type { InteractionRequestPurpose } from "../../interaction/types";

export function claudeCodeRequestPurpose(
  payload: Record<string, unknown>,
): InteractionRequestPurpose | undefined {
  if (isClaudeCodeTitleRequest(payload)) return "conversation_title";
  if (isClaudeCodeSecurityCheck(payload)) return "security_check";
  if (latestUserMessageContainsToolResult(payload.messages)) {
    return "tool_continuation";
  }
  return undefined;
}

function isClaudeCodeSecurityCheck(payload: Record<string, unknown>): boolean {
  if (
    !isRecord(payload.thinking) ||
    payload.thinking.type !== "disabled" ||
    !hasNoDeclaredTools(payload.tools) ||
    payload.context_management !== undefined ||
    payload.output_config !== undefined
  ) {
    return false;
  }
  const system = payload.system;
  if (!Array.isArray(system)) return false;
  return system.some(
    (block) =>
      isRecord(block) &&
      block.type === "text" &&
      typeof block.text === "string" &&
      block.text.startsWith(
        "You are a security monitor for autonomous AI coding agents.",
      ),
  );
}

function isClaudeCodeTitleRequest(payload: Record<string, unknown>): boolean {
  if (
    !isDisabledOrAbsentThinking(payload.thinking) ||
    payload.context_management !== undefined ||
    !hasNoDeclaredTools(payload.tools)
  ) {
    return false;
  }
  const outputConfig = payload.output_config;
  if (!isRecord(outputConfig) || !isRecord(outputConfig.format)) {
    return false;
  }
  const format = outputConfig.format;
  if (
    format.type !== "json_schema" ||
    (format.name !== undefined && format.name !== "response") ||
    !isRecord(format.schema)
  ) {
    return false;
  }
  const schema = format.schema;
  if (
    schema.type !== "object" ||
    schema.additionalProperties !== false ||
    !isRecord(schema.properties) ||
    !Array.isArray(schema.required)
  ) {
    return false;
  }
  const propertyNames = Object.keys(schema.properties);
  const title = schema.properties.title;
  return propertyNames.length === 1 &&
    propertyNames[0] === "title" &&
    isRecord(title) &&
    title.type === "string" &&
    schema.required.length === 1 &&
    schema.required[0] === "title";
}

function latestUserMessageContainsToolResult(value: unknown): boolean {
  if (!Array.isArray(value)) return false;
  for (let index = value.length - 1; index >= 0; index -= 1) {
    const message = value[index];
    if (!isRecord(message)) return false;
    if (message.role === "system") continue;
    if (message.role !== "user" || !Array.isArray(message.content)) {
      return false;
    }
    return message.content.some(
      (block) => isRecord(block) && block.type === "tool_result",
    );
  }
  return false;
}

function isDisabledOrAbsentThinking(value: unknown): boolean {
  return value === undefined || (isRecord(value) && value.type === "disabled");
}

function hasNoDeclaredTools(value: unknown): boolean {
  return (
    value === undefined ||
    value === null ||
    (Array.isArray(value) && value.length === 0)
  );
}
