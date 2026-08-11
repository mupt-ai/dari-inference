import type { InteractionRequest } from "../interaction/types";
import type { HarnessConversationIdentity } from "../runtime/harness_conversation_identity";
import { claudeSkillObservations } from "./skill_observations_claude";
import { codexExplicitSkillObservations } from "./skill_observations_codex";

export type SkillObservation = {
  toolCallId: string | null;
  capabilityId: string;
  observedName: string;
  evidenceSource: "codex_explicit_injection" | "anthropic_skill_activation";
};

export function inputSkillObservations(args: {
  request: InteractionRequest;
  harnessConversationIdentity?: HarnessConversationIdentity;
  limit: number;
}): SkillObservation[] {
  if (args.limit <= 0) return [];
  if (
    args.request.requestPurpose === undefined
    && args.request.sourceProtocol === "openai_responses"
    && args.harnessConversationIdentity?.kind === "codex_thread"
    && args.harnessConversationIdentity.userTurnId !== undefined
  ) {
    return codexExplicitSkillObservations(
      args.request,
      args.harnessConversationIdentity.userTurnId,
      args.limit,
    );
  }
  if (
    args.request.sourceProtocol === "anthropic_messages"
    && args.harnessConversationIdentity?.kind === "claude_code_session"
  ) {
    return claudeSkillObservations(args.request, args.limit);
  }
  return [];
}
