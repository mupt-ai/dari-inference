import { createHash } from "node:crypto";

import type { SourceProtocol } from "../interaction/types";

export type HarnessConversationIdentity =
  | {
      kind: "codex_thread";
      value: string;
      userTurnId?: string;
    }
  | {
      kind: "claude_code_session" | "openai_chat_session";
      value: string;
    };

export type HarnessConversationScope = {
  organizationId: string;
  routerId: string;
  apiKeyId: string | null;
  attributedUserId: string | null;
};

const PREFIX = "hconv_";
// The conversation id is the fallback provider prompt_cache_key for callers
// that send none (Codex sends thread metadata, not a cache key). OpenAI rejects
// a prompt_cache_key longer than 64 characters, so the id must fit that budget.
const MAX_CONVERSATION_ID_CHARS = 64;
const DIGEST_CHARS = MAX_CONVERSATION_ID_CHARS - PREFIX.length;

export function scopedHarnessConversationId(args: {
  identity: HarnessConversationIdentity;
  sourceProtocol: SourceProtocol;
  scope: HarnessConversationScope;
}): string {
  const subject = args.scope.apiKeyId !== null
    ? ["api_key", args.scope.apiKeyId]
    : args.scope.attributedUserId !== null
      ? ["user", args.scope.attributedUserId]
      : ["organization_runtime", args.scope.organizationId];
  const digest = createHash("sha256")
    .update(JSON.stringify([
      args.scope.organizationId,
      args.scope.routerId,
      subject,
      args.sourceProtocol,
      args.identity.kind,
      args.identity.value,
    ]))
    .digest("hex");
  return `${PREFIX}${digest.slice(0, DIGEST_CHARS)}`;
}
