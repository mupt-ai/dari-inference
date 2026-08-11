import { isRecord } from "@mupt-ai/dari-router/policy-engine";

import type {
  InteractionMessage,
  InteractionRequest,
  InteractionToolCall,
  InteractionToolResult,
} from "../interaction/types";
import type { SkillObservation } from "./skill_observations";

const MAX_CAPABILITY_ID_CHARS = 512;
const MAX_SKILL_NAME_CHARS = 512;
const MAX_SKILL_PATH_CHARS = 16 * 1024;
const CAPABILITY_PREFIX = "claude:name:";
const UNSAFE_DISPLAY_CHARACTERS = /[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/u;
const SKILL_NAME = new RegExp(
  "^[A-Za-z0-9][A-Za-z0-9_.@-]*"
  + "(?::[A-Za-z0-9][A-Za-z0-9_.@-]*"
  + "|(?:/[A-Za-z0-9][A-Za-z0-9_.@-]*)+:[A-Za-z0-9][A-Za-z0-9_.@-]*)?$",
);

export function claudeSkillObservations(
  request: InteractionRequest,
  limit: number,
): SkillObservation[] {
  return request.requestPurpose === "tool_continuation"
    ? confirmedSkillObservations(request, limit)
    : request.requestPurpose === undefined
      ? directSkillObservations(request, limit)
      : [];
}

function directSkillObservations(
  request: InteractionRequest,
  limit: number,
): SkillObservation[] {
  const message = latestUserMessage(request);
  if (message === undefined) return [];
  const observations: SkillObservation[] = [];
  for (let index = 0; index + 1 < message.content.length; index += 1) {
    const command = message.content[index];
    const expansion = message.content[index + 1];
    if (command.type !== "text" || expansion.type !== "text") continue;
    const name = commandName(command.text);
    if (name === undefined || !isSkillExpansion(expansion.text)) continue;
    observations.push(observation(name, null));
    if (observations.length === limit) break;
    index += 1;
  }
  return observations;
}

function confirmedSkillObservations(
  request: InteractionRequest,
  limit: number,
): SkillObservation[] {
  const confirmedGroups: SkillObservation[][] = [];
  let confirmedCount = 0;
  const skillCallsByResultIndex = callsByResultIndex(request);
  let index = request.items.length - 1;
  while (index >= 0) {
    const expansionEvidence = skillExpansionEvidence(request.items[index]);
    let resultStart = expansionEvidence === undefined ? index + 1 : index;
    while (resultStart > 0) {
      const item = request.items[resultStart - 1];
      if (item.type !== "tool_result") break;
      resultStart -= 1;
    }
    const resultEnd = expansionEvidence === undefined ? index + 1 : index;
    if (resultStart === resultEnd) break;

    const remaining = limit - confirmedCount;
    const group: SkillObservation[] = [];
    let inlineCount = 0;
    let forkedCount = 0;
    for (let resultIndex = resultStart; resultIndex < resultEnd; resultIndex += 1) {
      const item = request.items[resultIndex];
      if (item.type !== "tool_result") break;
      const call = skillCallsByResultIndex.get(resultIndex);
      const output = toolResultText(item);
      if (call === undefined || item.isError === true || output === undefined) continue;
      if (output === `Launching skill: ${call.name}`) {
        if (expansionEvidence !== undefined) {
          const evidence = expansionEvidence[inlineCount];
          if (evidence?.name !== undefined && evidence.name !== call.name) {
            return orderedGroups(confirmedGroups);
          }
          if (group.length < remaining) {
            group.push(observation(call.name, item.callId));
          }
        }
        inlineCount += 1;
        continue;
      }
      if (isForkedSkillResult(output, call.name)) {
        forkedCount += 1;
        if (group.length < remaining) {
          group.push(observation(call.name, item.callId));
        }
      }
    }
    if (expansionEvidence === undefined) {
      if (forkedCount === 0) break;
    } else if (inlineCount !== expansionEvidence.length) {
      break;
    }

    confirmedGroups.push(group);
    confirmedCount += group.length;
    if (confirmedCount === limit) break;
    index = resultStart - 1;
  }
  return orderedGroups(confirmedGroups);
}

function orderedGroups(groups: SkillObservation[][]): SkillObservation[] {
  groups.reverse();
  return groups.flat();
}

function skillCallName(item: InteractionToolCall): string | undefined {
  const input = item.input;
  if (
    item.kind !== "function"
    || item.namespace !== undefined
    || item.name !== "Skill"
    || !isRecord(input)
  ) {
    return undefined;
  }

  const inputKeys = Object.keys(input);
  if (
    inputKeys.some((key) => key !== "skill" && key !== "args")
    || (input.args !== undefined && typeof input.args !== "string")
  ) {
    return undefined;
  }
  return normalizedSkillName(input.skill);
}

function callsByResultIndex(
  request: InteractionRequest,
): Map<number, { name: string }> {
  const latestCalls = new Map<string, { name: string } | null>();
  const resultCalls = new Map<number, { name: string }>();
  for (let index = 0; index < request.items.length; index += 1) {
    const item = request.items[index];
    if (item.type === "tool_call") {
      const name = skillCallName(item);
      latestCalls.set(item.callId, name === undefined ? null : { name });
      continue;
    }
    if (item.type !== "tool_result") continue;
    const call = latestCalls.get(item.callId);
    if (call !== undefined && call !== null) resultCalls.set(index, call);
  }
  return resultCalls;
}

function skillExpansionEvidence(
  item: InteractionRequest["items"][number],
): Array<{ name?: string }> | undefined {
  if (item.type !== "message" || item.role !== "user" || item.content.length === 0) {
    return undefined;
  }
  const evidence: Array<{ name?: string }> = [];
  for (const part of item.content) {
    if (part.type !== "text") return undefined;
    if (isSkillExpansion(part.text)) {
      evidence.push({});
      continue;
    }
    const name = alreadyLoadedSkillName(part.text);
    if (name === undefined) return undefined;
    evidence.push({ name });
  }
  return evidence;
}

function isForkedSkillResult(output: string, name: string): boolean {
  if (output === `Skill "${name}" launched (forked execution, running in the background).`) {
    return true;
  }
  const completed = `Skill "${name}" completed (forked execution).\n\nResult:\n`;
  return output.startsWith(completed)
    && output.slice(completed.length).trim().length > 0;
}

function alreadyLoadedSkillName(text: string): string | undefined {
  const prefix = "Skill /";
  const marker = " is already loaded above; instructions unchanged.";
  if (!text.startsWith(prefix)) return undefined;
  const markerIndex = text.indexOf(marker, prefix.length);
  if (markerIndex < 0) return undefined;
  const suffix = text.slice(markerIndex + marker.length);
  if (suffix !== "" && !suffix.startsWith(" Arguments:")) return undefined;
  return normalizedSkillName(text.slice(prefix.length, markerIndex));
}

function toolResultText(result: InteractionToolResult): string | undefined {
  if (typeof result.output === "string") return result.output;
  if (
    Array.isArray(result.output)
    && result.output.length === 1
    && result.output[0].type === "text"
  ) {
    return result.output[0].text;
  }
  return undefined;
}

function latestUserMessage(
  request: InteractionRequest,
): InteractionMessage | undefined {
  for (let index = request.items.length - 1; index >= 0; index -= 1) {
    const item = request.items[index];
    if (item.type === "message" && (item.role === "system" || item.role === "developer")) {
      continue;
    }
    return item.type === "message" && item.role === "user" ? item : undefined;
  }
  return undefined;
}

function commandName(text: string): string | undefined {
  const firstBreak = text.indexOf("\n");
  const secondBreak = firstBreak < 0 ? -1 : text.indexOf("\n", firstBreak + 1);
  if (firstBreak < 0 || secondBreak < 0) return undefined;

  const firstLine = text.slice(0, firstBreak);
  const secondLine = text.slice(firstBreak + 1, secondBreak);
  const rest = text.slice(secondBreak + 1);
  const name = exactTagValue(firstLine, "command-message");
  const hasExactArguments = rest.startsWith("<command-args>")
    && (rest.endsWith("</command-args>") || rest.endsWith("</command-args>\n"));
  if (
    name === undefined
    || secondLine !== `<command-name>/${name}</command-name>`
    || (rest !== "" && !hasExactArguments)
  ) {
    return undefined;
  }
  return normalizedSkillName(name);
}

function isSkillExpansion(text: string): boolean {
  const prefix = "Base directory for this skill: ";
  if (!text.startsWith(prefix)) return false;
  const pathEnd = text.indexOf("\n", prefix.length);
  if (pathEnd < 0 || !text.slice(pathEnd).startsWith("\n\n")) return false;
  const path = normalizedSkillPath(text.slice(prefix.length, pathEnd));
  return path !== undefined && text.slice(pathEnd + 2).trim().length > 0;
}

function exactTagValue(line: string, tag: string): string | undefined {
  const prefix = `<${tag}>`;
  const suffix = `</${tag}>`;
  return line.startsWith(prefix) && line.endsWith(suffix)
    ? line.slice(prefix.length, -suffix.length)
    : undefined;
}

function observation(
  name: string,
  toolCallId: string | null,
): SkillObservation {
  return {
    toolCallId,
    capabilityId: `${CAPABILITY_PREFIX}${name}`,
    observedName: name,
    evidenceSource: "anthropic_skill_activation",
  };
}

function normalizedSkillName(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  const withoutLeadingSlash = value.startsWith("/") ? value.slice(1) : value;
  const normalized = withoutLeadingSlash.normalize("NFC").trim();
  return normalized.length > 0
    && normalized.length <= MAX_SKILL_NAME_CHARS
    && normalized.length <= MAX_CAPABILITY_ID_CHARS - CAPABILITY_PREFIX.length
    && SKILL_NAME.test(normalized)
    && !UNSAFE_DISPLAY_CHARACTERS.test(normalized)
    ? normalized
    : undefined;
}

function normalizedSkillPath(value: string): string | undefined {
  const normalized = value.normalize("NFC");
  return normalized.length > 0
    && normalized.length <= MAX_SKILL_PATH_CHARS
    && !UNSAFE_DISPLAY_CHARACTERS.test(normalized)
    ? normalized
    : undefined;
}
