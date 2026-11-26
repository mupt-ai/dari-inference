import { useEffect, useMemo, useState } from "react";

import {
  listCredentials,
  type ModelSource,
  type OrganizationCredential,
  type Router,
  type RouterModelGroup,
} from "@/lib/auth";
import {
  defaultModelSources,
  SUBSCRIPTION_ONLY_PROVIDERS,
} from "@/lib/routerProviderCredentials";
import { errorMessage } from "@/lib/utils";
import { providerRequiresRouterKey } from "@/routes/routerModels";

type RouterCredentialSnapshot = Pick<
  Router,
  | "id"
  | "updated_at"
  | "provider_credential_ids"
  | "model_sources"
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
  const [credentialsError, setCredentialsError] = useState<string | null>(null);
  const [providerCredentialIds, setProviderCredentialIds] = useState<
    Record<string, string>
  >(() => ({ ...(router?.provider_credential_ids ?? {}) }));
  const [sourceSelection, setSourceSelection] = useState<
    Record<string, ModelSource[]>
  >(() => ({ ...(router?.model_sources ?? {}) }));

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
    setSourceSelection({ ...(router?.model_sources ?? {}) });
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
  const modelSources = Object.fromEntries(
    models.map((model) => [model, sourceSelection[model] ?? defaultModelSources(model, modelGroups)]),
  );
  // Only a provider with a model listing "key" takes a saved key.
  const keyProviders = providers.filter(
    (provider) =>
      !SUBSCRIPTION_ONLY_PROVIDERS.has(provider) &&
      providerRequiresRouterKey(provider, modelGroups, models) &&
      models.some(
        (model) =>
          modelProviders[model] === provider && modelSources[model].includes("key"),
      ),
  );
  const missingUserKeyProviders = keyProviders.filter(
    (provider) => !providerCredentialIds[provider],
  );
  const providerCredentialIdUpdates = Object.fromEntries(
    keyProviders
      .filter((provider) => providerCredentialIds[provider])
      .map((provider) => [provider, providerCredentialIds[provider]]),
  );
  const hasChanges = router
    ? models.some(
        (model) =>
          modelSources[model].join() !==
          (router.model_sources[model] ?? defaultModelSources(model, modelGroups)).join(),
      ) ||
      keyProviders.some(
        (provider) =>
          providerCredentialIds[provider] !== router.provider_credential_ids[provider],
      )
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

  function handleModelSourcesChange(model: string, sources: ModelSource[]) {
    setSourceSelection((current) => ({ ...current, [model]: sources }));
  }

  return {
    credentials,
    credentialsError,
    handleModelSourcesChange,
    handleProviderCredentialChange,
    hasChanges,
    missingUserKeyProviders,
    modelSources,
    providerCredentialIds,
    providerCredentialIdUpdates,
    providers,
  };
}
