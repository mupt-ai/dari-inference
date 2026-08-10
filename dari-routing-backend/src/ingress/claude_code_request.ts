import { isRecord } from "@mupt-ai/dari-router";

import type { InteractionRequestPurpose } from "../interaction/types";

export function claudeCodeRequestPurpose(
  payload: Record<string, unknown>,
): InteractionRequestPurpose | undefined {
  if (
    payload.thinking !== undefined ||
    payload.context_management !== undefined ||
    !hasNoDeclaredTools(payload.tools)
  ) {
    return undefined;
  }
  const outputConfig = payload.output_config;
  if (!isRecord(outputConfig) || !isRecord(outputConfig.format)) {
    return undefined;
  }
  const format = outputConfig.format;
  if (
    format.type !== "json_schema" ||
    (format.name !== undefined && format.name !== "response") ||
    !isRecord(format.schema)
  ) {
    return undefined;
  }
  const schema = format.schema;
  if (
    schema.type !== "object" ||
    schema.additionalProperties !== false ||
    !isRecord(schema.properties) ||
    !Array.isArray(schema.required)
  ) {
    return undefined;
  }
  const propertyNames = Object.keys(schema.properties);
  const title = schema.properties.title;
  return propertyNames.length === 1 &&
    propertyNames[0] === "title" &&
    isRecord(title) &&
    title.type === "string" &&
    schema.required.length === 1 &&
    schema.required[0] === "title"
    ? "conversation_title"
    : undefined;
}

function hasNoDeclaredTools(value: unknown): boolean {
  return (
    value === undefined ||
    value === null ||
    (Array.isArray(value) && value.length === 0)
  );
}
