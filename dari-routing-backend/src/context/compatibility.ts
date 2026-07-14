import { HttpError } from "../http/errors";
import {
  modelSupportsImageInput,
  providerApiCanSerializeResponseFormat,
} from "../providers/model_capabilities";
import type { ModelRuntimeMetadata } from "../providers/pi";
import {
  effectiveReasoningForModel,
  requestedReasoningEffort,
} from "../providers/reasoning";
import type { HardCapability, InteractionRequest } from "../interaction/types";
import type { ReasoningEffort } from "../types";

export type CandidateMetadataLookup = (modelId: string) => ModelRuntimeMetadata;

export type CompatibleCandidates = {
  candidateModels: string[];
  reasoningEffortByModel: Map<string, ReasoningEffort | undefined>;
};

export function resolveCompatibleCandidates(args: {
  request: InteractionRequest;
  requiredCapabilities: readonly HardCapability[];
  candidateModels: string[];
  metadataLookup: CandidateMetadataLookup;
  defaultReasoningEffort?: ReasoningEffort;
  modelThinkingLevels?: Readonly<Record<string, ReasoningEffort[]>>;
}): CompatibleCandidates {
  const compatible: string[] = [];
  const reasoningEffortByModel = new Map<string, ReasoningEffort | undefined>();
  let anthropicToolChoiceRejected = false;
  let candidates = args.candidateModels.map((model) => ({ model, metadata: args.metadataLookup(model) }));

  if (args.requiredCapabilities.includes("image_input")) {
    candidates = candidates.filter(({ metadata }) => modelSupportsImageInput(metadata));
    if (candidates.length === 0) {
      throw new HttpError(
        400,
        "Image input is not supported by any enabled model for this router.",
        "unsupported_input_modality"
      );
    }
  }

  if (args.requiredCapabilities.includes("structured_output")) {
    candidates = candidates.filter(({ metadata }) => providerApiCanSerializeResponseFormat(metadata));
    if (candidates.length === 0) {
      throw new HttpError(
        400,
        "Structured output is not supported by any enabled model for this router.",
        "unsupported_response_format",
        "response_format"
      );
    }
  }

  for (const { model, metadata } of candidates) {
    try {
      const reasoningEffort = effectiveReasoningForModel({
        request: args.request,
        selectedModel: model,
        supportedLevels: metadata.supportedThinkingLevels,
        defaultReasoningEffort: args.defaultReasoningEffort,
      });
      if (
        reasoningEffort !== undefined &&
        metadata.model.api === "anthropic-messages" &&
        forcesToolUse(args.request.toolChoice)
      ) {
        anthropicToolChoiceRejected = true;
        continue;
      }
      const enabledLevels = args.modelThinkingLevels?.[model];
      const effectiveLevel = reasoningEffort ?? "off";
      if (enabledLevels && !enabledLevels.includes(effectiveLevel)) {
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

  if (anthropicToolChoiceRejected) {
    throw new HttpError(
      400,
      "Forced tool choice is not supported by any enabled model at the requested reasoning setting.",
      "unsupported_tool_choice",
      "tool_choice"
    );
  }

  const requested = requestedReasoningEffort(args.request);
  const fallback = requested ?? args.defaultReasoningEffort;
  const subject =
    fallback === undefined
      ? "The router's implicit reasoning default"
      : requested === undefined
        ? `the router's default thinking level '${fallback}'`
        : `reasoning_effort '${requested}'`;
  throw new HttpError(
    400,
    `${subject} is not supported by any enabled model for this router.`,
    "unsupported_reasoning_effort",
    requested === undefined ? undefined : "reasoning_effort"
  );
}

function forcesToolUse(choice: InteractionRequest["toolChoice"]): boolean {
  return choice === "required" || choice === "any" || (typeof choice === "object" && choice !== null);
}
