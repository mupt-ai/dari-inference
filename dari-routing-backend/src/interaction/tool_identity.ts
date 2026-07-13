import { HttpError } from "../http/errors";
import type { InteractionTool, ProviderIdentity } from "./types";

export function toolWireName(namespace: string | undefined, name: string): string {
  return namespace ? `${namespace}__${name}` : name;
}

export function toolsByWireName(tools: InteractionTool[]): Map<string, InteractionTool> {
  const indexed = new Map<string, InteractionTool>();
  for (const tool of tools) {
    const wireName = toolWireName(tool.namespace, tool.name);
    if (indexed.has(wireName)) {
      throw new HttpError(
        400,
        `Tool names must remain unique after namespace encoding; '${wireName}' is ambiguous.`,
        "invalid_request_error",
        "tools"
      );
    }
    indexed.set(wireName, tool);
  }
  return indexed;
}

export function providerToolCallIdentity(
  id: string,
  source: ProviderIdentity
): { callId: string; itemId?: string } {
  if (source.api !== "openai-responses" && source.api !== "azure-openai-responses") return { callId: id };
  const separator = id.indexOf("|");
  if (separator <= 0 || separator === id.length - 1) return { callId: id };
  return { callId: id.slice(0, separator), itemId: id.slice(separator + 1) };
}
