import type {
  ProviderKeySource,
  RouterModelGroup,
  SubscriptionOAuthProvider,
} from "./auth";
import { providerSupportsManagedKey } from "../routes/routerModels";

// The API credential behind a provider; a subscription provider still keeps
// one for the models that fall back to it.
export type ProviderKeyMode = "managed" | "existing";

// Model providers a personal subscription can serve, with the subscription
// that serves each.
export const SUBSCRIPTION_MODEL_PROVIDERS: Partial<
  Record<string, { oauthProvider: SubscriptionOAuthProvider; title: string }>
> = {
  anthropic: { oauthProvider: "anthropic_claude_code", title: "Claude Code" },
  openai: { oauthProvider: "openai_codex", title: "Codex" },
  meta: { oauthProvider: "meta_muse", title: "Muse Code" },
};

type RouterCredentialSnapshot = {
  provider_key_sources: Record<string, ProviderKeySource>;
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
