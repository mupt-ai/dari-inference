import { useEffect, useMemo, useState } from "react";

import {
  listCredentials,
  type AwsSigV4ProviderAuth,
  type OrganizationCredential,
  type ProviderKeySource,
  type Router,
  type RouterModelGroup,
} from "@/lib/auth";
import {
  awsSigV4ProviderAuthChanged,
  awsSigV4ProviderAuthMissing,
  awsSigV4ProviderAuthUpdate,
  emptyAwsSigV4ProviderAuth,
  initialProviderKeyMode,
  type ProviderKeyMode,
} from "@/lib/routerProviderCredentials";
import { errorMessage } from "@/lib/utils";
import {
  providerRequiresRouterKey,
} from "@/routes/routerModels";

type RouterCredentialSnapshot = Pick<
  Router,
  | "id"
  | "updated_at"
  | "provider_key_sources"
  | "provider_credential_ids"
  | "provider_auth"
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
  const [providerAwsAuth, setProviderAwsAuth] = useState<
    Record<string, AwsSigV4ProviderAuth>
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
    setProviderAwsAuth(
      Object.fromEntries(
        Object.entries(router?.provider_auth ?? {}).map(([provider, auth]) => [
          provider,
          emptyAwsSigV4ProviderAuth(auth.region),
        ]),
      ),
    );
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
          !router.provider_credential_ids[provider] &&
          !router.provider_auth?.[provider]
      )
    : [];
  const configuredAwsAuthProviders = router
    ? routerKeyProviders.filter(
        (provider) => router.provider_auth?.[provider]?.type === "aws_sigv4",
      )
    : [];
  const missingUserKeyProviders = routerKeyProviders.filter((provider) => {
    const mode = resolvedProviderKeyModes[provider];
    if (mode === "managed") return false;
    if (mode === "existing") return !providerCredentialIds[provider];
    if (mode === "aws_sigv4") {
      return awsSigV4ProviderAuthMissing(
        providerAwsAuth[provider],
        router?.provider_auth?.[provider],
      );
    }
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
  const providerAuthUpdates = Object.fromEntries(
    routerKeyProviders
      .filter((provider) => resolvedProviderKeyModes[provider] === "aws_sigv4")
      .map(
        (provider) =>
          [
            provider,
            awsSigV4ProviderAuthUpdate(
              providerAwsAuth[provider],
              router?.provider_auth?.[provider],
            ),
          ] as const,
      )
      .filter((entry): entry is readonly [string, AwsSigV4ProviderAuth] => entry[1] !== null),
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
          (nextMode === "new" && Boolean(providerKeys[provider]?.trim())) ||
          (nextMode === "aws_sigv4" &&
            awsSigV4ProviderAuthChanged(
              providerAwsAuth[provider],
              router.provider_auth?.[provider],
            ))
        );
      })
    : false;

  function handleProviderKeyChange(provider: string, value: string) {
    setProviderKeys((current) => ({ ...current, [provider]: value }));
  }

  function handleProviderAwsAuthChange(
    provider: string,
    field: Exclude<keyof AwsSigV4ProviderAuth, "type">,
    value: string,
  ) {
    setProviderAwsAuth((current) => {
      const existing = current[provider];
      const next: AwsSigV4ProviderAuth = existing
        ? { ...existing }
        : emptyAwsSigV4ProviderAuth();
      return {
        ...current,
        [provider]: { ...next, [field]: value },
      };
    });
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
    configuredAwsAuthProviders,
    configuredDirectKeyProviders,
    credentials,
    credentialsError,
    handleProviderAwsAuthChange,
    handleProviderCredentialChange,
    handleProviderKeyChange,
    handleProviderKeyModeChange,
    hasChanges,
    missingUserKeyProviders,
    providerAuthUpdates,
    providerAwsAuth,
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
