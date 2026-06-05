import { apiFetch } from "@/lib/api";

export type RoutingProviderCall = {
  id: string;
  purpose: string;
  provider: string;
  api: string;
  model: string;
  status: string;
  upstream_generation_id: string | null;
  upstream_request_id: string | null;
  upstream_response_id: string | null;
  error_code: string | null;
  error_message: string | null;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  total_tokens: number | null;
  latency_ms: number | null;
  created_at: string;
  completed_at: string | null;
  public_model: string | null;
};

export type RoutingSelection = {
  virtual_model: string;
  selector_model: string;
  requested_candidates: string[];
  effective_candidates: string[];
  ranked_models: string[];
  selected_model: string;
};

export type RoutingGeneration = {
  id: string;
  request_id: string;
  requested_model: string;
  selected_model: string | null;
  status: string;
  stream: boolean;
  error_code: string | null;
  error_message: string | null;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  total_tokens: number | null;
  created_at: string;
  completed_at: string | null;
  request_metadata: Record<string, unknown> | null;
  routing: Record<string, unknown> | null;
  routing_selection: RoutingSelection | null;
  stream_options: Record<string, unknown> | null;
  user: string | null;
  provider_calls: RoutingProviderCall[];
};

type GenerationsResponse = {
  generations: RoutingGeneration[];
};

export async function listGenerations(
  limit = 100
): Promise<RoutingGeneration[]> {
  const response = await apiFetch<GenerationsResponse>(
    `/api/v1/generations?limit=${limit}`
  );
  return response.generations;
}
