import { HttpError } from "../http/errors";
import type { Provider } from "../types";

const PROVIDER_PATTERN = /^[a-z][a-z0-9_.-]{0,119}$/;

export function providerForModel(model: string): Provider {
  const slash = model.indexOf("/");
  if (slash <= 0) {
    throw new HttpError(400, `Unsupported model provider for ${model}`, "unsupported_model", "model");
  }
  const provider = model.slice(0, slash).toLowerCase();
  if (!PROVIDER_PATTERN.test(provider)) {
    throw new HttpError(400, `Unsupported model provider for ${model}`, "unsupported_model", "model");
  }
  return provider;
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
