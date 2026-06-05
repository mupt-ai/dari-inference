import { apiFetch } from "@/lib/api";

export type ModelInfo = {
  id: string;
  object: "model";
  owned_by: string;
  name: string;
  provider: string;
  model_id: string;
  api: string;
  input: Array<"text" | "image">;
  reasoning: boolean;
  reasoning_levels: string[];
  context_window: number;
  max_tokens: number;
  pricing: {
    input: number;
    output: number;
    cache_read: number;
    cache_write: number;
  };
};

type ModelsResponse = {
  object: "list";
  data: ModelInfo[];
};

export async function listModels(): Promise<ModelInfo[]> {
  const response = await apiFetch<ModelsResponse>("/api/v1/models");
  return response.data;
}
