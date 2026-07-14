import { HttpError } from "../http/errors";
import {
  modelSupportsImageInput,
  providerApiCanSerializeResponseFormat,
} from "../providers/model_capabilities";
import type { ModelRuntimeMetadata } from "../providers/pi";
import { requestedReasoningEffort } from "../providers/reasoning";
import type { HardCapability, InteractionRequest } from "../interaction/types";
import {
  isReasoningEffort,
  type ReasoningEffort,
  type RoutingCandidate,
} from "../types";

export type CandidateMetadataLookup = (modelId: string) => ModelRuntimeMetadata;

export type CompatibleCandidates = {
  candidates: RoutingCandidate[];
};

export function resolveCompatibleCandidates(args: {
  request: InteractionRequest;
  requiredCapabilities: readonly HardCapability[];
  candidateModels: string[];
  metadataLookup: CandidateMetadataLookup;
  modelThinkingLevels?: Readonly<Record<string, ReasoningEffort[]>>;
}): CompatibleCandidates {
  const compatible: RoutingCandidate[] = [];
  let anthropicToolChoiceRejected = false;
  let candidates = args.candidateModels.map((model) => ({
    model,
    metadata: args.metadataLookup(model),
  }));

  if (args.requiredCapabilities.includes("image_input")) {
    candidates = candidates.filter(({ metadata }) => modelSupportsImageInput(metadata));
    if (candidates.length === 0) {
      throw new HttpError(
        400,
        "Image input is not supported by any enabled model for this router.",
        "unsupported_input_modality",
      );
    }
  }

  if (args.requiredCapabilities.includes("structured_output")) {
    candidates = candidates.filter(({ metadata }) =>
      providerApiCanSerializeResponseFormat(metadata),
    );
    if (candidates.length === 0) {
      throw new HttpError(
        400,
        "Structured output is not supported by any enabled model for this router.",
        "unsupported_response_format",
        "response_format",
      );
    }
  }

  const requested = requestedReasoningEffort(args.request);
  for (const { model, metadata } of candidates) {
    const supportedLevels = metadata.supportedThinkingLevels.filter(
      isReasoningEffort,
    );
    const configuredLevels = args.modelThinkingLevels?.[model] ?? supportedLevels;
    const enabledLevels = configuredLevels.filter(
      (level) => isReasoningEffort(level) && supportedLevels.includes(level),
    );
    const levels = requested === undefined
      ? enabledLevels
      : enabledLevels.includes(requested)
        ? [requested]
        : [];
    for (const reasoningEffort of levels) {
      if (
        reasoningEffort !== "off" &&
        metadata.model.api === "anthropic-messages" &&
        forcesToolUse(args.request.toolChoice)
      ) {
        anthropicToolChoiceRejected = true;
        continue;
      }
      compatible.push({ model, reasoningEffort });
    }
  }

  if (compatible.length > 0) return { candidates: compatible };

  if (anthropicToolChoiceRejected) {
    throw new HttpError(
      400,
      "Forced tool choice is not supported by any enabled model at the requested reasoning setting.",
      "unsupported_tool_choice",
      "tool_choice",
    );
  }

  throw new HttpError(
    400,
    requested === undefined
      ? "No enabled model/thinking-level pair is compatible with this request."
      : `reasoning_effort '${requested}' is not supported by any enabled model for this router.`,
    "unsupported_reasoning_effort",
    requested === undefined ? undefined : "reasoning_effort",
  );
}

function forcesToolUse(choice: InteractionRequest["toolChoice"]): boolean {
  return choice === "required" ||
    choice === "any" ||
    (typeof choice === "object" && choice !== null);
}
