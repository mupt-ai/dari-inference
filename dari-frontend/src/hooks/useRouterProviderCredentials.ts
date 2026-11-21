import { useEffect, useMemo, useState } from "react";

import {
  listCredentials,
  type OrganizationCredential,
  type ProviderKeySource,
  type Router,
  type RouterModelGroup,
} from "@/lib/auth";
import {
  initialProviderKeyMode,
  modelPlanProviders,
  SUBSCRIPTION_MODEL_PROVIDERS,
  SUBSCRIPTION_ONLY_PROVIDERS,
  type ProviderKeyMode,
} from "@/lib/routerProviderCredentials";
import { errorMessage } from "@/lib/utils";
import { providerRequiresRouterKey } from "@/routes/routerModels";

type RouterCredentialSnapshot = Pick<
  Router,
  | "id"
  | "updated_at"
  | "provider_key_sources"
  | "provider_credential_ids"
  | "subscription_providers"
  | "subscription_api_fallback_models"
>;

export function useRouterProviderCredentials({
  organizationId,
  models,
  modelGroups,
  modelProviders,
  router = null,
}: {
  organizationId: string;
  models: string[];
  modelGroups: RouterModelGroup[] | null;
  modelProviders: Record<string, string>;
  router?: RouterCredentialSnapshot | null;
}) {
  const [credentials, setCredentials] = useState<OrganizationCredential[] | null>(
    null,
  );
  // Model providers the signed-in user has a personal subscription for.
  const [connectedSubscriptionProviders, setConnectedSubscriptionProviders] =
    useState<Set<string> | null>(null);
  const [credentialsError, setCredentialsError] = useState<string | null>(null);
  const [providerCredentialIds, setProviderCredentialIds] = useState<
    Record<string, string>
  >({});
  const [providerKeyModes, setProviderKeyModes] = useState<
    Record<string, ProviderKeyMode>
  >({});
  const [subscriptionSelection, setSubscriptionSelection] = useState<string[]>([]);
  const [apiFallbackSelection, setApiFallbackSelection] = useState<string[]>([]);

  useEffect(() => {
    let cancelled = false;
    setCredentials(null);
    setConnectedSubscriptionProviders(null);
    setCredentialsError(null);
    listCredentials(organizationId)
      .then(({ credentials: items }) => {
        if (cancelled) return;
        setCredentials(
          items
            .filter(
              (credential) =>
                credential.credential_scope === "organization" &&
                credential.credential_kind === "secret" &&
                credential.provider !== null &&
                (credential.auth_scheme === "api_key" ||
                  credential.auth_scheme === "aws_sigv4" ||
                  credential.auth_scheme === "aws_assume_role" ||
                  credential.auth_scheme === "azure_api_key"),
            )
            .sort((left, right) =>
              (left.label || left.name).localeCompare(right.label || right.name),
            ),
        );
        setConnectedSubscriptionProviders(
          new Set(
            Object.entries(SUBSCRIPTION_MODEL_PROVIDERS)
              .filter(([, subscription]) =>
                items.some(
                  (credential) =>
                    credential.credential_scope === "user" &&
                    credential.oauth_provider === subscription?.oauthProvider,
                ),
              )
              .map(([provider]) => provider),
          ),
        );
      })
      .catch((loadError) => {
        if (cancelled) return;
        setCredentials([]);
        setCredentialsError(errorMessage(loadError));
      });
    return () => {
      cancelled = true;
    };
  }, [organizationId]);

  useEffect(() => {
    setProviderCredentialIds({ ...(router?.provider_credential_ids ?? {}) });
    setProviderKeyModes({});
    setSubscriptionSelection(router?.subscription_providers ?? []);
    setApiFallbackSelection(router?.subscription_api_fallback_models ?? []);
  }, [organizationId, router?.id, router?.updated_at]);

  const providers = useMemo(
    () =>
      [
        ...new Set(
          models.flatMap((model) =>
            modelProviders[model] ? [modelProviders[model]] : [],
          ),
        ),
      ],
    [models, modelProviders],
  );
  const routerKeyProviders = providers.filter(
    (provider) =>
      !SUBSCRIPTION_ONLY_PROVIDERS.has(provider) &&
      providerRequiresRouterKey(provider, modelGroups, models),
  );
  // A provider's models try the user's plans first only when one of its
  // enabled models has a plan offering, and only those models can fall back
  // to the API. Until the catalog loads, every model counts.
  const servedByPlans = (model: string) =>
    modelGroups === null || modelPlanProviders(model, modelGroups).length > 0;
  const subscriptionProviders = providers.filter(
    (provider) =>
      (SUBSCRIPTION_ONLY_PROVIDERS.has(provider) ||
        subscriptionSelection.includes(provider)) &&
      models.some(
        (model) => modelProviders[model] === provider && servedByPlans(model),
      ),
  );
  const subscriptionApiFallbackModels = models.filter(
    (model) =>
      apiFallbackSelection.includes(model) &&
      subscriptionProviders.includes(modelProviders[model]) &&
      !SUBSCRIPTION_ONLY_PROVIDERS.has(modelProviders[model]) &&
      servedByPlans(model),
  );
  const resolvedProviderKeyModes = useMemo(
    () =>
      Object.fromEntries(
        providers.map((provider) => [
          provider,
          providerKeyModes[provider] ??
            initialProviderKeyMode(provider, router, modelGroups, models),
        ]),
      ) as Record<string, ProviderKeyMode>,
    [providers, providerKeyModes, router, modelGroups, models],
  );
  const providerKeySources = useMemo<Record<string, ProviderKeySource>>(
    () =>
      Object.fromEntries(
        routerKeyProviders.map((provider) => [
          provider,
          resolvedProviderKeyModes[provider] === "managed" ? "managed" : "user",
        ]),
      ),
    [routerKeyProviders, resolvedProviderKeyModes],
  );
  const missingUserKeyProviders = routerKeyProviders.filter(
    (provider) =>
      resolvedProviderKeyModes[provider] === "existing" &&
      !providerCredentialIds[provider],
  );
  const providerCredentialIdUpdates = Object.fromEntries(
    routerKeyProviders
      .filter(
        (provider) =>
          resolvedProviderKeyModes[provider] === "existing" &&
          providerCredentialIds[provider],
      )
      .map((provider) => [provider, providerCredentialIds[provider]]),
  );
  const hasChanges = router
    ? !sameIdSet(subscriptionProviders, router.subscription_providers) ||
      !sameIdSet(
        subscriptionApiFallbackModels,
        router.subscription_api_fallback_models,
      ) ||
      routerKeyProviders.some((provider) => {
        const currentMode = initialProviderKeyMode(
          provider,
          router,
          modelGroups,
          models,
        );
        const nextMode = resolvedProviderKeyModes[provider];
        return (
          nextMode !== currentMode ||
          (nextMode === "existing" &&
            providerCredentialIds[provider] !==
              router.provider_credential_ids[provider])
        );
      })
    : false;

  function handleProviderCredentialChange(
    provider: string,
    credentialId: string,
  ) {
    setProviderCredentialIds((current) => {
      const next = { ...current };
      if (credentialId) next[provider] = credentialId;
      else delete next[provider];
      return next;
    });
  }

  function handleProviderKeyModeChange(
    provider: string,
    mode: ProviderKeyMode,
  ) {
    setProviderKeyModes((current) => ({ ...current, [provider]: mode }));
  }

  function handleProviderSubscriptionChange(provider: string, enabled: boolean) {
    setSubscriptionSelection((current) => toggled(current, provider, enabled));
  }

  function handleApiFallbackModelChange(model: string, enabled: boolean) {
    setApiFallbackSelection((current) => toggled(current, model, enabled));
  }

  return {
    connectedSubscriptionProviders,
    credentials,
    credentialsError,
    handleApiFallbackModelChange,
    handleProviderCredentialChange,
    handleProviderKeyModeChange,
    handleProviderSubscriptionChange,
    hasChanges,
    missingUserKeyProviders,
    providerCredentialIds,
    providerCredentialIdUpdates,
    providerKeyModes: resolvedProviderKeyModes,
    providerKeySources,
    providers,
    routerKeyProviders,
    subscriptionApiFallbackModels,
    subscriptionProviders,
  };
}

function toggled(items: string[], item: string, enabled: boolean): string[] {
  const rest = items.filter((value) => value !== item);
  return enabled ? [...rest, item] : rest;
}

function sameIdSet(a: string[], b: string[]): boolean {
  if (a.length !== b.length) return false;
  const expected = new Set(b);
  return a.every((item) => expected.has(item));
}
