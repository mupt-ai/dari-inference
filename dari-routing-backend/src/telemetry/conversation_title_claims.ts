import { isRecord } from "@dari/router-core";

import type { InteractionRequest } from "../interaction/types";
import { internalBackendFetch } from "../platform/internal_backend";
import type { ConversationTitleCandidate } from "./conversation_title_context";

export type ConversationTitleFailure =
  | "missing_api_key"
  | "claim_error"
  | "provider_error"
  | "invalid_structured_output";

export type ConversationTitleClaimPayload = {
  organization_id: string;
  router_id: string;
  api_key_id: string | null;
  attributed_user_id: string | null;
  source_protocol: InteractionRequest["sourceProtocol"];
  conversation_id: string;
  request_id: string;
  zdr: boolean;
  trigger: ConversationTitleCandidate["trigger"];
  observed_user_turn_count: number;
  user_turn_key: string | null;
};

export async function claimConversationTitle(
  payload: ConversationTitleClaimPayload,
): Promise<{ claimToken: string } | null> {
  try {
    const response = await internalBackendFetch(
      "/internal/routing/conversation-title-claims",
      payload,
    );
    if (!response.ok) {
      logConversationTitleFailure("claim_error");
      return null;
    }
    const body: unknown = await response.json().catch(() => null);
    if (!isRecord(body) || typeof body.claim_token !== "string") {
      return null;
    }
    return { claimToken: body.claim_token };
  } catch {
    logConversationTitleFailure("claim_error");
    return null;
  }
}

export async function releaseConversationTitleClaim(
  claimToken: string,
): Promise<void> {
  try {
    const response = await internalBackendFetch(
      "/internal/routing/conversation-title-claims/release",
      { claim_token: claimToken },
    );
    if (!response.ok) logConversationTitleFailure("claim_error");
  } catch {
    logConversationTitleFailure("claim_error");
  }
}

export async function safelyReleaseTitleClaim(
  claimToken: string,
  release: typeof releaseConversationTitleClaim,
): Promise<void> {
  try {
    await release(claimToken);
  } catch {
    logConversationTitleFailure("claim_error");
  }
}

export function logConversationTitleFailure(
  category: ConversationTitleFailure,
): void {
  console.error(`conversation title generation failed: ${category}`);
}
