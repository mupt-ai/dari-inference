type ModelCapabilityMetadata = {
  model: Record<string, unknown>;
};

export function modelSupportsImageInput(metadata: ModelCapabilityMetadata): boolean {
  return Array.isArray(metadata.model.input) && metadata.model.input.includes("image");
}

export function providerApiCanSerializeResponseFormat(metadata: ModelCapabilityMetadata): boolean {
  return (
    metadata.model.api === "openai-responses" ||
    metadata.model.api === "azure-openai-responses" ||
    metadata.model.api === "openai-completions"
  );
}
