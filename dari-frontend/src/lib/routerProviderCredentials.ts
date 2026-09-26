import type {
  ProviderKeySource,
  RouterModelGroup,
} from "./auth";
import { providerSupportsManagedKey } from "../routes/routerModels";

export type ProviderKeyMode = "managed" | "existing";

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
