import type {
  InteractionMessage,
  InteractionRequest,
} from "../interaction/types";
import type { SkillObservation } from "./skill_observations";

const CAPABILITY_PREFIX = "unattributed:name:";
const MAX_CAPABILITY_ID_CHARS = 512;
const MAX_SKILL_NAME_CHARS = 64;
const MAX_SKILL_PATH_CHARS = 16 * 1024;
const PI_SKILL_CLOSE = "\n</skill>";
const SKILL_NAME = /^[A-Za-z0-9][A-Za-z0-9._-]*$/u;
const UNSAFE_DISPLAY_CHARACTERS = /[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/u;

/** Parse the exact expansion emitted by Pi for `/skill:name [arguments]`. */
export function piStyleExplicitSkillObservations(
  request: InteractionRequest,
  limit: number,
): SkillObservation[] {
  if (limit <= 0) return [];
  return trailingUserMessages(request)
    .flatMap((message) => {
      const textParts = message.content.filter((part) => part.type === "text");
      if (
        textParts.length !== 1
        || message.content.some(
          (part) => part.type !== "text" && part.type !== "image",
        )
      ) return [];
      const name = piStyleSkillName(textParts[0].text);
      return name === undefined ? [] : [observation(name)];
    })
    .slice(0, limit);
}

function observation(name: string): SkillObservation {
  return {
    toolCallId: null,
    capabilityId: `${CAPABILITY_PREFIX}${name}`,
    observedName: name,
    evidenceSource: "skill_command_expansion",
  };
}

function trailingUserMessages(
  request: InteractionRequest,
): InteractionMessage[] {
  let index = request.items.length - 1;
  while (index >= 0) {
    const item = request.items[index];
    if (
      item.type === "message"
      && (item.role === "system" || item.role === "developer")
    ) {
      index -= 1;
      continue;
    }
    break;
  }

  const messages: InteractionMessage[] = [];
  while (index >= 0) {
    const item = request.items[index];
    if (item.type !== "message" || item.role !== "user") break;
    messages.push(item);
    index -= 1;
  }
  return messages.reverse();
}

function piStyleSkillName(text: string): string | undefined {
  const namePrefix = '<skill name="';
  if (!text.startsWith(namePrefix)) return undefined;

  const nameEnd = text.indexOf('" location="', namePrefix.length);
  if (nameEnd < 0) return undefined;
  const locationStart = nameEnd + '" location="'.length;
  const locationEnd = text.indexOf('">\n', locationStart);
  if (locationEnd < 0) return undefined;

  const bodyStart = locationEnd + '">\n'.length;
  const bodyEnd = piStyleSkillBodyEnd(text, bodyStart);
  if (bodyEnd < 0) return undefined;

  const name = normalizedSkillName(text.slice(namePrefix.length, nameEnd));
  const location = text.slice(locationStart, locationEnd);
  const body = text.slice(bodyStart, bodyEnd);
  const referencesPrefix = "References are relative to ";
  const referencesEnd = body.indexOf(".\n\n", referencesPrefix.length);
  if (
    name === undefined
    || location.length === 0
    || location.length > MAX_SKILL_PATH_CHARS
    || UNSAFE_DISPLAY_CHARACTERS.test(location)
    || !body.startsWith(referencesPrefix)
    || referencesEnd < 0
    || body.slice(referencesEnd + ".\n\n".length).trim() === ""
  ) {
    return undefined;
  }
  return name;
}

function piStyleSkillBodyEnd(
  text: string,
  bodyStart: number,
): number {
  let lastNonWhitespace = text.length - 1;
  while (lastNonWhitespace >= 0 && /\s/u.test(text[lastNonWhitespace])) {
    lastNonWhitespace -= 1;
  }

  let candidate = text.indexOf(PI_SKILL_CLOSE, bodyStart);
  while (candidate >= 0) {
    const suffixStart = candidate + PI_SKILL_CLOSE.length;
    if (
      suffixStart === text.length
      || (
        text.startsWith("\n\n", suffixStart)
        && suffixStart + 2 <= lastNonWhitespace
      )
    ) {
      return candidate;
    }
    candidate = text.indexOf(PI_SKILL_CLOSE, suffixStart);
  }
  return -1;
}

function normalizedSkillName(value: string): string | undefined {
  const normalized = value.normalize("NFC").trim();
  return normalized.length > 0
    && normalized.length <= MAX_SKILL_NAME_CHARS
    && normalized.length <= MAX_CAPABILITY_ID_CHARS - CAPABILITY_PREFIX.length
    && SKILL_NAME.test(normalized)
    && !UNSAFE_DISPLAY_CHARACTERS.test(normalized)
    ? normalized
    : undefined;
}
