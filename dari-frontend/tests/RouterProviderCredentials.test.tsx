import { expect, test } from "bun:test";

import type { RouterModelGroup } from "../src/lib/auth";
import {
  initialProviderKeyMode,
  PROVIDER_KEY_MODE_OPTIONS,
} from "../src/lib/routerProviderCredentials";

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

test("limits router credential sources to managed or saved credentials", () => {
  expect(PROVIDER_KEY_MODE_OPTIONS).toEqual([
    { value: "managed", label: "Managed" },
    { value: "existing", label: "Saved Credential" },
  ]);
});

test("initializes router credential mode without inline-secret states", () => {
  const referenced = {
    provider_key_sources: { openai: "user" as const },
    provider_credential_ids: { openai: "cred_openai" },
  };
  const legacyDirect = {
    provider_key_sources: { openai: "user" as const },
    provider_credential_ids: {},
  };
  const managed = {
    provider_key_sources: { openai: "managed" as const },
    provider_credential_ids: {},
  };

  expect(
    initialProviderKeyMode("openai", referenced, modelGroups, [
      "openai/gpt-5.5",
    ]),
  ).toBe("existing");
  expect(
    initialProviderKeyMode("openai", legacyDirect, modelGroups, [
      "openai/gpt-5.5",
    ]),
  ).toBe("existing");
  expect(
    initialProviderKeyMode("openai", managed, modelGroups, [
      "openai/gpt-5.5",
    ]),
  ).toBe("managed");
});
