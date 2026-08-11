import type {
  InteractionMessage,
  InteractionRequest,
} from "../interaction/types";
import type { SkillObservation } from "./skill_observations";

const MAX_CAPABILITY_ID_CHARS = 512;
const MAX_SKILL_NAME_CHARS = 512;
const MAX_SKILL_PATH_CHARS = 16 * 1024;
const CAPABILITY_PREFIX = "codex:name:";
const UNSAFE_DISPLAY_CHARACTERS = /[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/u;
const SKILL_NAME = /^[A-Za-z0-9][A-Za-z0-9_:-]*$/;
const SKILL_MENTION = /\$([A-Za-z0-9][A-Za-z0-9_:-]*)/gu;

export function codexExplicitSkillObservations(
  request: InteractionRequest,
  currentTurnId: string,
  limit: number,
): SkillObservation[] {
  let currentUserStart = request.items.length;
  while (currentUserStart > 0) {
    const item = request.items[currentUserStart - 1];
    if (item.type !== "message" || item.role !== "user") break;
    currentUserStart -= 1;
  }
  const parsed: Array<{
    message: InteractionMessage;
    skill?: { name: string };
  }> = [];
  for (let index = currentUserStart; index < request.items.length; index += 1) {
    const message = request.items[index];
    if (message.type !== "message" || message.role !== "user") continue;
    parsed.push({ message, skill: parseCodexSkillMessage(message) });
  }

  const tagged: SkillObservation[] = [];
  const taggedNames = new Set<string>();
  for (const { message, skill } of parsed) {
    if (
      message.clientTurnId === currentTurnId
      && skill !== undefined
      && !taggedNames.has(skill.name)
    ) {
      taggedNames.add(skill.name);
      tagged.push(observation(skill.name));
      if (tagged.length === limit) break;
    }
  }
  if (tagged.length > 0) return tagged;

  const mentionedNames = new Set<string>();
  const observed: SkillObservation[] = [];
  const observedNames = new Set<string>();
  for (const { message, skill } of parsed) {
    if (skill !== undefined) {
      if (
        message.clientTurnId === undefined
        && mentionedNames.has(skill.name)
        && !observedNames.has(skill.name)
      ) {
        observedNames.add(skill.name);
        observed.push(observation(skill.name));
        if (observed.length === limit) break;
      }
      continue;
    }
    for (const match of textParts(message).join("").matchAll(SKILL_MENTION)) {
      if (match[1] !== undefined) mentionedNames.add(match[1]);
    }
  }
  return observed;
}

function observation(name: string): SkillObservation {
  return {
    toolCallId: null,
    capabilityId: `${CAPABILITY_PREFIX}${name}`,
    observedName: name,
    evidenceSource: "codex_explicit_injection",
  };
}

function parseCodexSkillMessage(
  message: InteractionMessage,
): { name: string } | undefined {
  if (message.content.length !== 1 || message.content[0].type !== "text") {
    return undefined;
  }
  const text = message.content[0].text;
  const prefix = "<skill>\n<name>";
  if (!text.startsWith(prefix) || !text.endsWith("\n</skill>")) return undefined;

  const nameEnd = text.indexOf("</name>\n<path>", prefix.length);
  if (nameEnd < 0) return undefined;
  const pathStart = nameEnd + "</name>\n<path>".length;
  const pathEnd = text.indexOf("</path>\n", pathStart);
  if (pathEnd < 0) return undefined;
  const bodyStart = pathEnd + "</path>\n".length;
  const bodyEnd = text.length - "\n</skill>".length;
  if (bodyEnd <= bodyStart || text.slice(bodyStart, bodyEnd).trim().length === 0) {
    return undefined;
  }

  const name = normalizedSkillName(text.slice(prefix.length, nameEnd));
  const path = normalizedSkillPath(text.slice(pathStart, pathEnd));
  return name === undefined || path === undefined ? undefined : { name };
}

function normalizedSkillName(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  const normalized = value.normalize("NFC").trim();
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

function textParts(message: InteractionMessage): string[] {
  return message.content.flatMap((part) => part.type === "text" ? [part.text] : []);
}
