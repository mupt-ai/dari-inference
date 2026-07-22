import { HttpError } from "../http/errors";
import type { InteractionTool, ProviderIdentity } from "./types";

export function toolWireName(namespace: string | undefined, name: string): string {
  return namespace ? `${namespace}__${name}` : name;
}

export function toolsByWireName(tools: InteractionTool[]): Map<string, InteractionTool> {
  const indexed = new Map<string, InteractionTool>();
  for (const tool of tools) {
    if (tool.kind === "hosted") continue;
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

export function providerToolCallId(
  callId: string,
  itemId: string | undefined,
  providerApi: string | null
): string {
  if (!itemId || !usesResponsesToolCallIds(providerApi)) return callId;
  return `${callId}|${itemId}`;
}

export function providerToolCallIdentity(
  id: string,
  source: ProviderIdentity
): { callId: string; itemId?: string } {
  if (!usesResponsesToolCallIds(source.api)) return { callId: id };
  const separator = id.indexOf("|");
  if (separator <= 0 || separator === id.length - 1) return { callId: id };
  return { callId: id.slice(0, separator), itemId: id.slice(separator + 1) };
}

function usesResponsesToolCallIds(api: string | null): boolean {
  return api === "openai-responses" || api === "azure-openai-responses";
}
