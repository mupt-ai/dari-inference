// Built-in execution provider presentation and endpoint defaults. Mirrors the
// control plane's provider defaults in
// dari-backend/libs/application/.../routing_model_catalog/providers.py; keep
// the two in sync when adding a provider.

const PROVIDER_LABELS: Record<string, string> = {
  openai: "OpenAI",
  anthropic: "Anthropic",
  fireworks: "Fireworks",
  meta: "Meta",
  openrouter: "OpenRouter",
  xai: "xAI",
  dari: "Dari",
};

/** Display label for a provider slug; custom slugs title-case per segment. */
export function providerLabel(provider: string): string {
  const known = PROVIDER_LABELS[provider.toLowerCase()];
  if (known) return known;
  return (
    provider
      .split(/[._-]+/)
      .filter(Boolean)
      .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
      .join(" ") || provider
  );
}

const PROVIDER_BASE_URLS: Record<string, string> = {
  openai: "https://api.openai.com/v1",
  anthropic: "https://api.anthropic.com",
  fireworks: "https://api.fireworks.ai/inference/v1",
  openrouter: "https://openrouter.ai/api/v1",
  xai: "https://api.x.ai/v1",
};

/** Endpoint fallback when neither the resolved config nor the registry has one. */
export function defaultBaseUrl(provider: string): string | null {
  return PROVIDER_BASE_URLS[provider.toLowerCase()] ?? null;
}
