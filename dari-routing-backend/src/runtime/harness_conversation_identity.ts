import { createHash } from "node:crypto";

import type { SourceProtocol } from "../interaction/types";

export type HarnessConversationIdentity = {
  kind: "claude_code_session" | "codex_thread" | "openai_chat_session";
  value: string;
};

export type HarnessConversationScope = {
  organizationId: string;
  routerId: string;
  apiKeyId: string | null;
  attributedUserId: string | null;
};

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
  return `hconv_${digest}`;
}
