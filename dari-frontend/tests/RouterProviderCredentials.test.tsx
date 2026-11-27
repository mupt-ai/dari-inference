import { expect, mock, test } from "bun:test";
import { renderToStaticMarkup } from "react-dom/server";

import type { ModelSource, RouterModelGroup } from "../src/lib/auth";

const modelGroups: RouterModelGroup[] = [
  {
    provider: "openai",
    provider_label: "OpenAI",
    models: [
      {
        id: "openai/gpt-5.5",
        provider: "openai",
        display_name: "GPT 5.5",
        cost: { input: 1, output: 2 },
        supported_thinking_levels: ["medium"],
        supports_managed_key: true,
      },
    ],
  },
];

test("sends each model's sources, and saved keys only for providers a model lists Key for", async () => {
  // The same module mock as the other credentials tests, which share the
  // process: a narrower one leaves them missing exports.
  mock.module("@/lib/auth", () => ({
    completeSubscriptionOAuth: () => undefined,
    createProviderCredential: () => undefined,
    deleteProviderCredential: () => undefined,
    listCredentials: () => new Promise(() => undefined),
    markCredentialAvailable: () => undefined,
    renameSubscription: () => undefined,
    startSubscriptionOAuth: () => undefined,
    updateProviderCredential: () => undefined,
  }));
  const utils = await import("../src/lib/utils");
  mock.module("@/lib/utils", () => utils);
  const routerModels = await import("../src/routes/routerModels");
  mock.module("@/routes/routerModels", () => routerModels);
  const providerCredentials = await import("../src/lib/routerProviderCredentials");
  mock.module("@/lib/routerProviderCredentials", () => providerCredentials);
  const { useRouterProviderCredentials } = await import(
    "../src/hooks/useRouterProviderCredentials"
  );
  const save = (
    modelSources?: Record<string, ModelSource[]>,
    providerCredentialIds: Record<string, string> = {},
  ) => {
    let payload: unknown = null;
    function Probe() {
      const credentials = useRouterProviderCredentials({
        organizationId: "org_1",
        models: ["openai/gpt-5.5"],
        modelGroups,
        modelProviders: { "openai/gpt-5.5": "openai" },
        router: modelSources
          ? {
              id: "rtr_1",
              updated_at: "2026-11-25T00:00:00Z",
              provider_credential_ids: providerCredentialIds,
              model_sources: modelSources,
            }
          : null,
      });
      payload = {
        model_sources: credentials.modelSources,
        provider_credential_ids: credentials.providerCredentialIdUpdates,
        missing: credentials.missingUserKeyProviders,
      };
      return null;
    }
    renderToStaticMarkup(<Probe />);
    return payload;
  };

  // A new model defaults to its plans, and plans take no saved key.
  expect(save()).toEqual({
    model_sources: { "openai/gpt-5.5": ["plan"] },
    provider_credential_ids: {},
    missing: [],
  });
  expect(save({ "openai/gpt-5.5": ["plan", "managed"] })).toEqual({
    model_sources: { "openai/gpt-5.5": ["plan", "managed"] },
    provider_credential_ids: {},
    missing: [],
  });
  expect(save({ "openai/gpt-5.5": ["plan", "key"] })).toEqual({
    model_sources: { "openai/gpt-5.5": ["plan", "key"] },
    provider_credential_ids: {},
    missing: ["openai"],
  });
  expect(save({ "openai/gpt-5.5": ["key", "managed"] }, { openai: "cred_openai" })).toEqual({
    model_sources: { "openai/gpt-5.5": ["key", "managed"] },
    provider_credential_ids: { openai: "cred_openai" },
    missing: [],
  });
});

test("a custom model defaults to its own key and asks for no saved key", async () => {
  const { useRouterProviderCredentials } = await import(
    "../src/hooks/useRouterProviderCredentials"
  );
  const customGroups: RouterModelGroup[] = [
    ...modelGroups,
    {
      provider: "acme",
      provider_label: "Acme",
      custom: true,
      models: [
        {
          id: "acme/house-model",
          provider: "acme",
          display_name: "House Model",
          cost: { input: 1, output: 2 },
          credential_id: "cred_acme",
          custom: true,
        },
      ],
    },
  ];
  let payload: unknown = null;
  function Probe() {
    const credentials = useRouterProviderCredentials({
      organizationId: "org_1",
      models: ["openai/gpt-5.5", "acme/house-model"],
      modelGroups: customGroups,
      modelProviders: { "openai/gpt-5.5": "openai", "acme/house-model": "acme" },
    });
    payload = {
      model_sources: credentials.modelSources,
      provider_credential_ids: credentials.providerCredentialIdUpdates,
      missing: credentials.missingUserKeyProviders,
    };
    return null;
  }
  renderToStaticMarkup(<Probe />);

  expect(payload).toEqual({
    model_sources: { "openai/gpt-5.5": ["plan"], "acme/house-model": ["key"] },
    provider_credential_ids: {},
    missing: [],
  });
});
