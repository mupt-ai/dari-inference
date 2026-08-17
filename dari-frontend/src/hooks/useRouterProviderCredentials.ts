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
  type ProviderKeyMode,
} from "@/lib/routerProviderCredentials";
import { errorMessage } from "@/lib/utils";
import {
  providerRequiresRouterKey,
} from "@/routes/routerModels";

type RouterCredentialSnapshot = Pick<
  Router,
  "id" | "updated_at" | "provider_key_sources" | "provider_credential_ids"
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
    null
  );
  const [credentialsError, setCredentialsError] = useState<string | null>(null);
  const [providerKeys, setProviderKeys] = useState<Record<string, string>>({});
  const [providerCredentialIds, setProviderCredentialIds] = useState<
    Record<string, string>
  >({});
  const [providerKeyModes, setProviderKeyModes] = useState<
    Record<string, ProviderKeyMode>
  >({});

  useEffect(() => {
    let cancelled = false;
    setCredentials(null);
    setCredentialsError(null);
    listCredentials(organizationId)
      .then((items) => {
        if (cancelled) return;
        setCredentials(
          items
            .filter(
              (credential) =>
                credential.credential_scope === "organization" &&
                credential.credential_kind === "secret"
            )
            .sort((left, right) => left.name.localeCompare(right.name))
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
    setProviderKeys({});
    setProviderCredentialIds({ ...(router?.provider_credential_ids ?? {}) });
    setProviderKeyModes({});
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
    [models, modelProviders]
  );
  const routerKeyProviders = providers.filter((provider) =>
    providerRequiresRouterKey(provider, modelGroups, models)
  );
  const resolvedProviderKeyModes = useMemo(
    () =>
      Object.fromEntries(
        providers.map((provider) => [
          provider,
          providerKeyModes[provider] ??
            initialProviderKeyMode(provider, router, modelGroups, models),
        ])
      ) as Record<string, ProviderKeyMode>,
    [providers, providerKeyModes, router, modelGroups, models]
  );
  const providerKeySources = useMemo<Record<string, ProviderKeySource>>(
    () =>
      Object.fromEntries(
        routerKeyProviders.map((provider) => [
          provider,
          resolvedProviderKeyModes[provider] === "managed" ? "managed" : "user",
        ])
      ),
    [routerKeyProviders, resolvedProviderKeyModes]
  );
  const configuredDirectKeyProviders = router
    ? routerKeyProviders.filter(
        (provider) =>
          router.provider_key_sources[provider] === "user" &&
          !router.provider_credential_ids[provider]
      )
    : [];
  const missingUserKeyProviders = routerKeyProviders.filter((provider) => {
    const mode = resolvedProviderKeyModes[provider];
    if (mode === "managed") return false;
    if (mode === "existing") return !providerCredentialIds[provider];
    if (providerKeys[provider]?.trim()) return false;
    return !configuredDirectKeyProviders.includes(provider);
  });
  const providerKeyUpdates = Object.fromEntries(
    routerKeyProviders
      .filter((provider) => resolvedProviderKeyModes[provider] === "new")
      .map((provider) => [provider, providerKeys[provider]?.trim() ?? ""])
      .filter(([, key]) => key !== "")
  );
  const providerCredentialIdUpdates = Object.fromEntries(
    routerKeyProviders
      .filter(
        (provider) =>
          resolvedProviderKeyModes[provider] === "existing" &&
          providerCredentialIds[provider]
      )
      .map((provider) => [provider, providerCredentialIds[provider]])
  );
  const hasChanges = router
    ? routerKeyProviders.some((provider) => {
        const currentMode = initialProviderKeyMode(
          provider,
          router,
          modelGroups,
          models
        );
        const nextMode = resolvedProviderKeyModes[provider];
        return (
          nextMode !== currentMode ||
          (nextMode === "existing" &&
            providerCredentialIds[provider] !==
              router.provider_credential_ids[provider]) ||
          (nextMode === "new" && Boolean(providerKeys[provider]?.trim()))
        );
      })
    : false;

  function handleProviderKeyChange(provider: string, value: string) {
    setProviderKeys((current) => ({ ...current, [provider]: value }));
  }

  function handleProviderCredentialChange(provider: string, credentialId: string) {
    setProviderCredentialIds((current) => {
      const next = { ...current };
      if (credentialId) next[provider] = credentialId;
      else delete next[provider];
      return next;
    });
  }

  function handleProviderKeyModeChange(
    provider: string,
    mode: ProviderKeyMode
  ) {
    setProviderKeyModes((current) => ({ ...current, [provider]: mode }));
  }

  return {
    configuredDirectKeyProviders,
    credentials,
    credentialsError,
    handleProviderCredentialChange,
    handleProviderKeyChange,
    handleProviderKeyModeChange,
    hasChanges,
    missingUserKeyProviders,
    providerCredentialIds,
    providerCredentialIdUpdates,
    providerKeys,
    providerKeyModes: resolvedProviderKeyModes,
    providerKeySources,
    providerKeyUpdates,
    providers,
    routerKeyProviders,
  };
}
