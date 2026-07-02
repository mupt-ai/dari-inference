import { HttpError } from "./errors";
import type { Provider } from "./types";

export function providerForModel(model: string): Provider {
  if (model.startsWith("openai/")) return "openai";
  if (model.startsWith("anthropic/")) return "anthropic";
  if (model.startsWith("baseten/")) return "baseten";
  if (model.startsWith("fireworks/")) return "fireworks";
  throw new HttpError(400, `Unsupported model provider for ${model}`, "unsupported_model", "model");
}

export function nativeModelId(model: string): string {
  return model.slice(`${providerForModel(model)}/`.length);
}

export function requireCandidateModels(value: unknown): string[] {
  if (!Array.isArray(value) || value.length === 0) {
    throw new HttpError(
      400,
      "routing.candidate_models must include at least one model.",
      "invalid_routing_request",
      "routing.candidate_models"
    );
  }
  const candidates = value.map((item, index) => {
    if (typeof item !== "string" || item.trim() === "") {
      throw new HttpError(
        400,
        "routing.candidate_models must contain non-empty strings.",
        "invalid_routing_request",
        `routing.candidate_models[${index}]`
      );
    }
    providerForModel(item);
    return item;
  });
  return [...new Set(candidates)];
}
