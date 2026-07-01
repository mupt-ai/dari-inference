import { HttpError } from "./errors";
import type { ModelRuntimeMetadata } from "./pi";
import { needsDefaultReasoning } from "./pi_options";
import {
  DEFAULT_REQUIRED_REASONING,
  effectiveReasoningForModel,
  normalizeRequestedReasoning,
} from "./reasoning";
import type { ChatCompletionRequest, ReasoningEffort } from "./types";

export type CandidateMetadataLookup = (modelId: string) => ModelRuntimeMetadata;

export type ReasoningCompatibleCandidates = {
  candidateModels: string[];
  reasoningEffortByModel: Map<string, ReasoningEffort | undefined>;
};

export function resolveReasoningCompatibleCandidates(args: {
  request: ChatCompletionRequest;
  candidateModels: string[];
  metadataLookup: CandidateMetadataLookup;
}): ReasoningCompatibleCandidates {
  const compatible: string[] = [];
  const reasoningEffortByModel = new Map<string, ReasoningEffort | undefined>();

  for (const model of args.candidateModels) {
    const metadata = args.metadataLookup(model);
    try {
      const reasoningEffort = effectiveReasoningForModel({
        request: args.request,
        selectedModel: model,
        supportedLevels: metadata.supportedThinkingLevels,
        implicitReasoningEffort: needsDefaultReasoning(metadata.model)
          ? DEFAULT_REQUIRED_REASONING
          : undefined,
      });
      compatible.push(model);
      reasoningEffortByModel.set(model, reasoningEffort);
    } catch (error) {
      if (error instanceof HttpError && error.code === "unsupported_reasoning_effort") {
        continue;
      }
      throw error;
    }
  }

  if (compatible.length > 0) {
    return { candidateModels: compatible, reasoningEffortByModel };
  }

  const requested = normalizeRequestedReasoning(args.request);
  const subject =
    requested === undefined
      ? "The router's implicit reasoning default"
      : `reasoning_effort '${requested}'`;
  throw new HttpError(
    400,
    `${subject} is not supported by any enabled model for this router.`,
    "unsupported_reasoning_effort",
    requested === undefined ? undefined : "reasoning_effort"
  );
}
