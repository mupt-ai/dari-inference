import { createHash } from "node:crypto";

import { interactionLooseChain } from "../context/interaction_fingerprint";
import type {
  InteractionContent,
  InteractionItem,
  InteractionRequest,
} from "../interaction/types";
import type { HarnessConversationIdentity } from "../runtime/harness_conversation_identity";
import { extractInteractionObservability } from "./interaction_observability";

const EXCERPT_EDGE_CHARACTERS = 512;
export const TITLE_MAX_GRAPHEMES = 80;
const BIDI_CONTROL_CHARACTERS =
  /[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]/gu;
const CONTROL_CHARACTERS = /[\u0000-\u001f\u007f-\u009f]/gu;

export type ConversationTitleCandidate = {
  trigger: "initial_candidate" | "user_turn";
  observedUserTurnCount: number;
  userTurnKey: string | null;
};

export type ConversationTitleContext = Array<{
  source: string;
  excerpt: string;
}>;

type UserTurnGrouping = "anthropic_message" | "messages" | "client_turn_id";

type UserTextTurn = {
  text: string;
  key?: string;
};

type UserTurnAnalysis = {
  turns: UserTextTurn[];
  latestGroupIsUserTurn: boolean;
};

export function conversationTitleEvidence(args: {
  interaction: InteractionRequest;
  isNewConversation: boolean;
  routerId: string;
  harnessConversationIdentity?: HarnessConversationIdentity;
}): {
  candidate: ConversationTitleCandidate;
  context: ConversationTitleContext;
} | null {
  const turnGrouping = titleTurnGrouping(
    args.interaction.sourceProtocol,
    args.harnessConversationIdentity,
  );
  const analysis = analyzeUserTurns(
    args.interaction,
    turnGrouping.grouping,
    turnGrouping.currentUserTurnId,
  );
  const candidate = conversationTitleCandidate(
    args.interaction,
    args.isNewConversation,
    analysis,
    args.routerId,
  );
  if (candidate === null) return null;
  const context = conversationTitleContextFromTurns(
    args.interaction,
    analysis.turns,
  );
  return context === null ? null : { candidate, context };
}

function titleTurnGrouping(
  sourceProtocol: InteractionRequest["sourceProtocol"],
  identity: HarnessConversationIdentity | undefined,
): { grouping: UserTurnGrouping; currentUserTurnId?: string } {
  if (sourceProtocol === "anthropic_messages") {
    return { grouping: "anthropic_message" };
  }
  if (identity?.kind === "codex_thread") {
    return {
      grouping: "client_turn_id",
      ...(identity.userTurnId === undefined
        ? {}
        : { currentUserTurnId: identity.userTurnId }),
    };
  }
  return { grouping: "messages" };
}

function conversationTitleCandidate(
  interaction: InteractionRequest,
  isNewConversation: boolean,
  analysis: UserTurnAnalysis,
  routerId: string,
): ConversationTitleCandidate | null {
  const observedUserTurnCount = analysis.turns.length;
  if (analysis.latestGroupIsUserTurn) {
    const userTurnKey = semanticUserTurnKey(
      interaction,
      routerId,
      analysis.turns.at(-1),
    );
    return { trigger: "user_turn", observedUserTurnCount, userTurnKey };
  }
  if (isNewConversation) {
    return {
      trigger: "initial_candidate",
      observedUserTurnCount,
      userTurnKey: null,
    };
  }
  return null;
}

function analyzeUserTurns(
  interaction: InteractionRequest,
  grouping: UserTurnGrouping,
  currentUserTurnId?: string,
): UserTurnAnalysis {
  if (grouping === "anthropic_message") {
    const groups = anthropicUserGroups(interaction.items);
    const latestGroup = groups.at(-1);
    return {
      turns: groups.flatMap((group) =>
        group.hasToolResult || group.text === null
          ? []
          : [{ text: group.text }],
      ),
      latestGroupIsUserTurn:
        latestGroup !== undefined &&
        !latestGroup.hasToolResult &&
        latestGroup.text !== null,
    };
  }
  return {
    turns: userTextTurns(interaction, grouping, currentUserTurnId),
    latestGroupIsUserTurn:
      extractInteractionObservability(interaction).requestKind ===
      "user_message",
  };
}

function userTextTurns(
  interaction: InteractionRequest,
  grouping: UserTurnGrouping,
  currentUserTurnId?: string,
): UserTextTurn[] {
  const turns: UserTextTurn[] = [];
  const indexByClientTurnId = new Map<string, number>();
  const unkeyedUserTexts: string[] = [];
  for (const item of interaction.items) {
    if (item.type !== "message" || item.role !== "user") continue;
    const text = contentText(item.content);
    if (text === null) continue;
    if (grouping === "client_turn_id" && item.clientTurnId) {
      const existingIndex = indexByClientTurnId.get(item.clientTurnId);
      if (existingIndex !== undefined) {
        turns[existingIndex] = { text, key: item.clientTurnId };
        continue;
      }
      indexByClientTurnId.set(item.clientTurnId, turns.length);
      turns.push({ text, key: item.clientTurnId });
      continue;
    }
    if (grouping === "client_turn_id" && currentUserTurnId) {
      unkeyedUserTexts.push(text);
    } else {
      turns.push({ text });
    }
  }
  if (
    grouping === "client_turn_id" &&
    currentUserTurnId &&
    !indexByClientTurnId.has(currentUserTurnId)
  ) {
    const currentText = unkeyedUserTexts.at(-1);
    if (currentText !== undefined) {
      turns.push({ text: currentText, key: currentUserTurnId });
    }
  }
  return turns;
}

function anthropicUserGroups(
  items: ReadonlyArray<InteractionItem>,
): Array<{ text: string | null; hasToolResult: boolean }> {
  const groups: Array<{ text: string | null; hasToolResult: boolean }> = [];
  let texts: string[] = [];
  let hasToolResult = false;
  let hasUserItem = false;
  const flush = () => {
    if (!hasUserItem) return;
    groups.push({
      text: normalizeDisplayText(texts.join("\n")),
      hasToolResult,
    });
    texts = [];
    hasToolResult = false;
    hasUserItem = false;
  };

  for (const item of items) {
    if (item.type === "message" && item.role === "user") {
      hasUserItem = true;
      const text = contentText(item.content);
      if (text !== null) texts.push(text);
      continue;
    }
    if (item.type === "tool_result") {
      hasUserItem = true;
      hasToolResult = true;
      continue;
    }
    if (
      item.type === "message" &&
      (item.role === "system" || item.role === "developer")
    ) {
      continue;
    }
    flush();
  }
  flush();
  return groups;
}

function semanticUserTurnKey(
  interaction: InteractionRequest,
  routerId: string,
  latestUserTurn: UserTextTurn | undefined,
): string | null {
  const evidence =
    latestUserTurn?.key === undefined
      ? interactionLooseChain(routerId, interaction).at(-1)
      : `client_turn_id\0${latestUserTurn.key}`;
  if (evidence === undefined) return null;
  return createHash("sha256")
    .update(`conversation_title_user_turn\0${evidence}`)
    .digest("hex");
}

export function conversationTitleContext(
  interaction: InteractionRequest,
  userTurnGrouping: UserTurnGrouping = "messages",
  currentUserTurnId?: string,
): ConversationTitleContext | null {
  return conversationTitleContextFromTurns(
    interaction,
    analyzeUserTurns(interaction, userTurnGrouping, currentUserTurnId).turns,
  );
}

function conversationTitleContextFromTurns(
  interaction: InteractionRequest,
  userTurns: UserTextTurn[],
): ConversationTitleContext | null {
  const userMessages = userTurns.map((turn) => turn.text);

  if (userMessages.length === 1) {
    return [{ source: "user_message", excerpt: excerpt(userMessages[0]) }];
  }
  if (userMessages.length >= 2) {
    return [
      { source: "first_user_message", excerpt: excerpt(userMessages[0]) },
      {
        source: "latest_user_message",
        excerpt: excerpt(userMessages[userMessages.length - 1]),
      },
    ];
  }

  for (let index = interaction.items.length - 1; index >= 0; index -= 1) {
    const text = fallbackItemText(interaction.items[index]);
    if (text) {
      return [{ source: "latest_text_item", excerpt: excerpt(text) }];
    }
  }
  return null;
}

export function sanitizeConversationTitle(value: string): string | null {
  const displayText = normalizeDisplayText(value);
  if (displayText === null) return null;

  const normalized = removeWrappingQuotes(displayText);
  if (!normalized) return null;

  const graphemes = [
    ...new Intl.Segmenter(undefined, { granularity: "grapheme" }).segment(
      normalized,
    ),
  ].map((part) => part.segment);
  if (graphemes.length <= TITLE_MAX_GRAPHEMES) return normalized;
  return `${graphemes.slice(0, TITLE_MAX_GRAPHEMES - 1).join("")}…`;
}

function fallbackItemText(item: InteractionItem): string | null {
  if (item.type === "message") return contentText(item.content);
  if (item.type !== "tool_result") return null;
  if (typeof item.output === "string") return normalizeDisplayText(item.output);
  return Array.isArray(item.output) ? contentText(item.output) : null;
}

function contentText(content: InteractionContent[]): string | null {
  return normalizeDisplayText(
    content
      .flatMap((part) => (part.type === "text" ? [part.text] : []))
      .join("\n"),
  );
}

function normalizeDisplayText(value: string): string | null {
  const normalized = value
    .normalize("NFC")
    .replace(CONTROL_CHARACTERS, " ")
    .replace(BIDI_CONTROL_CHARACTERS, "")
    .replace(/\s+/gu, " ")
    .trim();
  return normalized || null;
}

function excerpt(value: string): string {
  const characters = Array.from(value);
  const fullExcerptLength = EXCERPT_EDGE_CHARACTERS * 2;
  if (characters.length <= fullExcerptLength) return value;
  const omitted = characters.length - fullExcerptLength;
  return `${characters.slice(0, EXCERPT_EDGE_CHARACTERS).join("")} …[${omitted} characters omitted]… ${characters
    .slice(-EXCERPT_EDGE_CHARACTERS)
    .join("")}`;
}

function removeWrappingQuotes(value: string): string {
  const quotePairs: Array<[string, string]> = [
    ['"', '"'],
    ["'", "'"],
    ["“", "”"],
    ["‘", "’"],
    ["`", "`"],
  ];
  for (const [opening, closing] of quotePairs) {
    if (
      value.length >= 2 &&
      value.startsWith(opening) &&
      value.endsWith(closing)
    ) {
      return value.slice(opening.length, -closing.length).trim();
    }
  }
  return value;
}
