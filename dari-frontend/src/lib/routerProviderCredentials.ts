import type {
  ModelSource,
  RouterModelGroup,
  SubscriptionOAuthProvider,
} from "./auth";

// A model added without sources uses its plans when a plan serves it, so
// nothing is billed unless the router says so. Any other model (a custom one,
// or one only API providers such as Fireworks serve) uses the router's key.
export function defaultModelSources(
  modelId: string,
  groups: RouterModelGroup[] | null,
): ModelSource[] {
  return modelPlanProviders(modelId, groups).length > 0 ? ["plan"] : ["key"];
}
export const DEFAULT_RESET_MIN_HOURS = 24;

// Model providers a personal subscription can serve, with the subscription
// that serves each. Insertion order is the order a model tries the plans that
// offer it: makers' plans first, then the multi-model plans. The backend
// (SUBSCRIPTION_OAUTH_PROVIDERS) and gateway (SUBSCRIPTION_MODEL_PROVIDERS)
// keep the same order.
export const SUBSCRIPTION_MODEL_PROVIDERS: Partial<
  Record<string, { oauthProvider: SubscriptionOAuthProvider; title: string }>
> = {
  anthropic: { oauthProvider: "anthropic_claude_code", title: "Claude Code" },
  openai: { oauthProvider: "openai_codex", title: "Codex" },
  xai: { oauthProvider: "xai_grok", title: "Grok" },
  meta: { oauthProvider: "meta_muse", title: "Muse Code" },
  "opencode-go": { oauthProvider: "opencode_go", title: "OpenCode Go" },
  "vercel-token-pass": { oauthProvider: "vercel_token_pass", title: "Vercel Token Pass" },
};

// The plan providers with a catalog offering of the model, in the order the
// model tries them.
export function modelPlanProviders(
  modelId: string,
  groups: RouterModelGroup[] | null,
): string[] {
  const offered = new Set(
    (groups ?? []).flatMap((group) =>
      group.models
        .filter((model) => model.id === modelId && !model.custom)
        .map((model) => model.provider),
    ),
  );
  return Object.keys(SUBSCRIPTION_MODEL_PROVIDERS).filter((provider) =>
    offered.has(provider),
  );
}

// Providers only a personal subscription serves: these plans have no API
// credential behind them, so they take no router key and always use it.
export const SUBSCRIPTION_ONLY_PROVIDERS = new Set([
  "opencode-go",
  "vercel-token-pass",
]);
