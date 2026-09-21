import { useEffect, useMemo, useState } from "react";

import {
  listCredentials,
  type OrganizationCredential,
  type ProviderKeySource,
  type Router,
  type RouterModelGroup,
  type SubscriptionFallbackModel,
} from "@/lib/auth";
import { canonicalModelRows } from "@/lib/routerModelProviderSelection";
import { subscriptionFallbackOffering } from "../lib/subscriptionFallback";
import {
  initialProviderKeyMode,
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
>;

export function useRouterProviderCredentials({
  organizationId,
  models,
  modelGroups,
  modelProviders,
  subscriptionFallbackModels = {},
  router = null,
}: {
  organizationId: string;
  models: string[];
  modelGroups: RouterModelGroup[] | null;
  modelProviders: Record<string, string>;
  // A fallback's execution provider needs a router credential like any
  // enabled model's provider.
  subscriptionFallbackModels?: Record<string, SubscriptionFallbackModel>;
  router?: RouterCredentialSnapshot | null;
}) {
  const [credentials, setCredentials] = useState<OrganizationCredential[] | null>(
    null,
  );
  const [credentialsError, setCredentialsError] = useState<string | null>(null);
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
  }, [organizationId, router?.id, router?.updated_at]);

  const fallbackProviders = useMemo(() => {
    const rowsById = new Map(
      canonicalModelRows(modelGroups ?? []).map((row) => [row.id, row]),
    );
    return Object.fromEntries(
      Object.values(subscriptionFallbackModels).flatMap((fallback) => {
        const provider = subscriptionFallbackOffering(
          rowsById.get(fallback.model),
          fallback,
        )?.model.provider;
        return provider ? [[fallback.model, provider]] : [];
      }),
    ) as Record<string, string>;
  }, [modelGroups, subscriptionFallbackModels]);
  const credentialModels = useMemo(
    () => [...new Set([...models, ...Object.keys(fallbackProviders)])],
    [models, fallbackProviders],
  );
  const providers = useMemo(
    () =>
      [
        ...new Set([
          ...models.flatMap((model) =>
            modelProviders[model] ? [modelProviders[model]] : [],
          ),
          ...Object.values(fallbackProviders),
        ]),
      ],
    [models, modelProviders, fallbackProviders],
  );
  const routerKeyProviders = providers.filter((provider) =>
    providerRequiresRouterKey(provider, modelGroups, credentialModels),
  );
  const resolvedProviderKeyModes = useMemo(
    () =>
      Object.fromEntries(
        providers.map((provider) => [
          provider,
          providerKeyModes[provider] ??
            initialProviderKeyMode(provider, router, modelGroups, credentialModels),
        ]),
      ) as Record<string, ProviderKeyMode>,
    [providers, providerKeyModes, router, modelGroups, credentialModels],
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
    ? routerKeyProviders.some((provider) => {
        const currentMode = initialProviderKeyMode(
          provider,
          router,
          modelGroups,
          credentialModels,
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

  return {
    credentials,
    credentialsError,
    handleProviderCredentialChange,
    handleProviderKeyModeChange,
    hasChanges,
    missingUserKeyProviders,
    providerCredentialIds,
    providerCredentialIdUpdates,
    providerKeyModes: resolvedProviderKeyModes,
    providerKeySources,
    providers,
    routerKeyProviders,
  };
}
