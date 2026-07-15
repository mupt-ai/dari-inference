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

test("defines one three-mode provider credential contract", () => {
  expect(PROVIDER_KEY_MODE_OPTIONS).toEqual([
    { value: "managed", label: "Managed" },
    { value: "existing", label: "Existing" },
    { value: "new", label: "New" },
  ]);
});

test("initializes edit mode from the router's stored credential shape", () => {
  const referenced = {
    id: "rtr_existing",
    updated_at: "2026-07-14T00:00:00Z",
    provider_key_sources: { openai: "user" as const },
    provider_credential_ids: { openai: "cred_openai" },
  };
  const direct = {
    ...referenced,
    id: "rtr_direct",
    provider_credential_ids: {},
  };
  const managed = {
    ...referenced,
    id: "rtr_managed",
    provider_key_sources: { openai: "managed" as const },
    provider_credential_ids: {},
  };

  expect(
    initialProviderKeyMode("openai", referenced, modelGroups, [
      "openai/gpt-5.5",
    ])
  ).toBe("existing");
  expect(
    initialProviderKeyMode("openai", direct, modelGroups, ["openai/gpt-5.5"])
  ).toBe("new");
  expect(
    initialProviderKeyMode("openai", managed, modelGroups, ["openai/gpt-5.5"])
  ).toBe("managed");
});
