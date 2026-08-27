import { expect, test } from "bun:test";

import type { RouterModelGroup } from "../src/lib/auth";
import {
  awsSigV4ProviderAuthChanged,
  awsSigV4ProviderAuthMissing,
  awsSigV4ProviderAuthUpdate,
  emptyAwsSigV4ProviderAuth,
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

test("defines provider credential modes including AWS IAM", () => {
  expect(PROVIDER_KEY_MODE_OPTIONS).toEqual([
    { value: "managed", label: "Managed" },
    { value: "existing", label: "Saved Key" },
    { value: "new", label: "API Key" },
    { value: "aws_sigv4", label: "AWS IAM" },
  ]);
});

test("initializes edit mode from the router's stored credential shape", () => {
  const referenced = {
    id: "rtr_existing",
    updated_at: "2026-07-14T00:00:00Z",
    provider_key_sources: { openai: "user" as const },
    provider_credential_ids: { openai: "cred_openai" },
    provider_auth: {},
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
  expect(
    initialProviderKeyMode(
      "amazon-bedrock",
      {
        ...direct,
        provider_key_sources: { "amazon-bedrock": "user" },
        provider_auth: {
          "amazon-bedrock": { type: "aws_sigv4", region: "us-east-1" },
        },
      },
      modelGroups,
      ["anthropic/claude-sonnet-4-6"],
    ),
  ).toBe("aws_sigv4");
  expect(
    initialProviderKeyMode(
      "openai",
      { ...direct, provider_auth: undefined },
      modelGroups,
      ["openai/gpt-5.5"],
    ),
  ).toBe("new");
});

test("preserves unchanged stored AWS secrets without resending them", () => {
  const existing = { type: "aws_sigv4" as const, region: "us-east-1" };
  const draft = emptyAwsSigV4ProviderAuth(existing.region);

  expect(awsSigV4ProviderAuthChanged(draft, existing)).toBe(false);
  expect(awsSigV4ProviderAuthMissing(draft, existing)).toBe(false);
  expect(awsSigV4ProviderAuthUpdate(draft, existing)).toBeNull();
});

test("builds a region-only update without resending stored AWS secrets", () => {
  const existing = { type: "aws_sigv4" as const, region: "us-east-1" };
  const draft = emptyAwsSigV4ProviderAuth("us-west-2");

  expect(awsSigV4ProviderAuthChanged(draft, existing)).toBe(true);
  expect(awsSigV4ProviderAuthMissing(draft, existing)).toBe(false);
  expect(awsSigV4ProviderAuthUpdate(draft, existing)).toEqual({
    type: "aws_sigv4",
    access_key_id: "",
    secret_access_key: "",
    region: "us-west-2",
  });
});

test("requires a complete replacement when AWS credentials change", () => {
  const existing = { type: "aws_sigv4" as const, region: "us-east-1" };
  const partial = {
    ...emptyAwsSigV4ProviderAuth(existing.region),
    secret_access_key: "replacement-secret",
  };

  expect(awsSigV4ProviderAuthChanged(partial, existing)).toBe(true);
  expect(awsSigV4ProviderAuthMissing(partial, existing)).toBe(true);
  expect(awsSigV4ProviderAuthUpdate(partial, existing)).toBeNull();
});

test("normalizes complete AWS credential updates and omits empty session tokens", () => {
  const draft = {
    ...emptyAwsSigV4ProviderAuth(),
    access_key_id: "  AKIAEXAMPLE  ",
    secret_access_key: "  replacement-secret  ",
    session_token: "   ",
    region: "  us-west-2  ",
  };

  expect(awsSigV4ProviderAuthMissing(draft, undefined)).toBe(false);
  expect(awsSigV4ProviderAuthUpdate(draft)).toEqual({
    type: "aws_sigv4",
    access_key_id: "AKIAEXAMPLE",
    secret_access_key: "replacement-secret",
    region: "us-west-2",
  });
});
