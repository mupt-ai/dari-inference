import type {
  CreateRouterInput,
  RouterModelGroup,
  RouterTemplate,
} from "@/lib/auth";

export function templateRequiresCredentials(
  template: RouterTemplate,
  modelGroups: RouterModelGroup[],
): boolean {
  if (
    Object.values(template.provider_key_sources).some(
      (source) => source === "user",
    )
  ) {
    return true;
  }

  const liveModels = new Map(
    modelGroups.flatMap((group) =>
      group.models.map(
        (model) => [`${model.id}\u0000${model.provider}`, model] as const,
      ),
    ),
  );
  return template.enabled_models.some((modelId) => {
    const provider = template.model_providers[modelId];
    return (
      liveModels.get(`${modelId}\u0000${provider}`)?.supports_managed_key !== true
    );
  });
}

export function templateMatchesQuery(
  template: RouterTemplate,
  searchQuery: string,
): boolean {
  const query = searchQuery.trim().toLowerCase();
  if (!query) return true;

  const providerTerms = Object.entries(template.provider_key_sources).flatMap(
    ([provider, source]) => [
      provider,
      source,
      source === "managed" ? "managed Dari key" : "your key user credential",
    ],
  );

  return [
    template.name,
    template.description ?? "",
    template.routing_strategy,
    ...template.enabled_models,
    ...template.eval_ids,
    ...template.fast_models,
    ...Object.values(template.model_thinking_levels).flat(),
    ...providerTerms,
  ].some((term) => term.toLowerCase().includes(query));
}

export function createRouterInputFromTemplate(
  template: RouterTemplate,
): CreateRouterInput {
  return {
    name: template.name,
    enabled_models: [...template.enabled_models],
    model_providers: { ...template.model_providers },
    provider_keys: {},
    provider_key_sources: { ...template.provider_key_sources },
    eval_ids: [...template.eval_ids],
    routing_strategy: template.routing_strategy,
    ...(template.custom_config
      ? { custom_config: template.custom_config }
      : {}),
    model_thinking_levels: Object.fromEntries(
      Object.entries(template.model_thinking_levels).map(([model, levels]) => [
        model,
        [...levels],
      ]),
    ),
    fast_models: [...template.fast_models],
    speculative_routing: template.speculative_routing,
    primary_retries: template.primary_retries,
    model_fallback_enabled: template.model_fallback_enabled,
    fallback_requires_different_provider:
      template.fallback_requires_different_provider,
    personal_oauth_enabled: template.personal_oauth_enabled,
    personal_oauth_fallback_enabled: template.personal_oauth_fallback_enabled,
  };
}
