import type {
  ResolvedProviderKeySource,
  RouterModelGroup,
  SubscriptionOAuthProvider,
} from "./auth";
import { providerSupportsManagedKey } from "../routes/routerModels";

// The API credential behind a provider; a subscription provider still keeps
// one for the models that fall back to it.
export type ProviderKeyMode = "managed" | "existing";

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
  "github-copilot": { oauthProvider: "github_copilot", title: "GitHub Copilot" },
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
  "github-copilot",
  "opencode-go",
  "vercel-token-pass",
]);

type RouterCredentialSnapshot = {
  provider_key_sources: Record<string, ResolvedProviderKeySource>;
  provider_credential_ids: Record<string, string>;
};

export function initialProviderKeyMode(
  provider: string,
  router: RouterCredentialSnapshot | null,
  modelGroups: RouterModelGroup[] | null,
  models: string[],
): ProviderKeyMode {
  if (router?.provider_credential_ids[provider]) return "existing";
  if (router?.provider_key_sources[provider] === "managed") return "managed";
  if (router?.provider_key_sources[provider] === "user") return "existing";
  return providerSupportsManagedKey(provider, modelGroups, models)
    ? "managed"
    : "existing";
}
