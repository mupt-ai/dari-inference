import { HttpError } from "../http/errors";
import { modelSupportsImageInput, type ModelRuntimeMetadata } from "../providers/pi";
import {
  effectiveReasoningForModel,
  normalizeRequestedReasoning,
} from "../providers/reasoning";
import type { HardCapability } from "../interaction/types";
import type { ChatCompletionRequest, ReasoningEffort } from "../types";

export type CandidateMetadataLookup = (modelId: string) => ModelRuntimeMetadata;

export type CompatibleCandidates = {
  candidateModels: string[];
  reasoningEffortByModel: Map<string, ReasoningEffort | undefined>;
};

export function resolveCompatibleCandidates(args: {
  request: ChatCompletionRequest;
  requiredCapabilities: readonly HardCapability[];
  candidateModels: string[];
  metadataLookup: CandidateMetadataLookup;
}): CompatibleCandidates {
  const compatible: string[] = [];
  const reasoningEffortByModel = new Map<string, ReasoningEffort | undefined>();
  let anthropicToolChoiceRejected = false;
  let imageCompatibleCandidateFound = false;
  const imageInputRequired = args.requiredCapabilities.includes("image_input");

  for (const model of args.candidateModels) {
    const metadata = args.metadataLookup(model);
    if (imageInputRequired && !modelSupportsImageInput(metadata)) continue;
    imageCompatibleCandidateFound = true;
    try {
      const reasoningEffort = effectiveReasoningForModel({
        request: args.request,
        selectedModel: model,
        supportedLevels: metadata.supportedThinkingLevels,
      });
      if (
        reasoningEffort !== undefined &&
        metadata.model.api === "anthropic-messages" &&
        forcesToolUse(args.request.tool_choice)
      ) {
        anthropicToolChoiceRejected = true;
        continue;
      }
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

  if (imageInputRequired && !imageCompatibleCandidateFound) {
    throw new HttpError(
      400,
      "Image input is not supported by any enabled model for this router.",
      "unsupported_input_modality"
    );
  }

  if (anthropicToolChoiceRejected) {
    throw new HttpError(
      400,
      "Forced tool choice is not supported by any enabled model at the requested reasoning setting.",
      "unsupported_tool_choice",
      "tool_choice"
    );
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

function forcesToolUse(choice: ChatCompletionRequest["tool_choice"]): boolean {
  return choice === "required" || choice === "any" || (typeof choice === "object" && choice !== null);
}
