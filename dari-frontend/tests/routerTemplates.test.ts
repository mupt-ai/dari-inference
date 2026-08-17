import { expect, test } from "bun:test";

import type { RouterModelGroup, RouterTemplate } from "../src/lib/auth";
import {
  createRouterInputFromTemplate,
  templateMatchesQuery,
  templateRequiresCredentials,
} from "../src/lib/routerTemplates";

function templateFixture(
  overrides: Partial<RouterTemplate> = {},
): RouterTemplate {
  return {
    id: "rtpl_coding",
    name: "Coding Router",
    description: "Optimized for coding tasks.",
    enabled_models: ["openai/gpt-5", "anthropic/claude-sonnet-4"],
    model_providers: {
      "openai/gpt-5": "openai",
      "anthropic/claude-sonnet-4": "anthropic",
    },
    provider_key_sources: { openai: "managed", anthropic: "managed" },
    eval_ids: ["eval_swebench"],
    routing_strategy: "custom",
    custom_config: {
      rules: [{ when: "coding", use: "openai/gpt-5", thinking_level: "high" }],
      default: "anthropic/claude-sonnet-4",
      default_thinking_level: "medium",
    },
    model_thinking_levels: {
      "openai/gpt-5": ["high"],
      "anthropic/claude-sonnet-4": ["medium"],
    },
    fast_models: ["openai/gpt-5"],
    speculative_routing: false,
    primary_retries: 3,
    model_fallback_enabled: true,
    fallback_requires_different_provider: false,
    personal_oauth_enabled: true,
    personal_oauth_fallback_enabled: false,
    created_by_user_id: "user_admin",
    created_at: "2026-07-17T00:00:00Z",
    updated_at: "2026-07-17T01:00:00Z",
    published_at: "2026-07-17T02:00:00Z",
    ...overrides,
  };
}

function managedModelGroups(): RouterModelGroup[] {
  return [
    {
      provider: "openai",
      provider_label: "OpenAI",
      models: [
        {
          id: "openai/gpt-5",
          provider: "openai",
          display_name: "GPT-5",
          cost: { input: 1, output: 2 },
          supports_managed_key: true,
        },
      ],
    },
    {
      provider: "anthropic",
      provider_label: "Anthropic",
      models: [
        {
          id: "anthropic/claude-sonnet-4",
          provider: "anthropic",
          display_name: "Claude Sonnet 4",
          cost: { input: 1, output: 2 },
          supports_managed_key: true,
        },
      ],
    },
  ];
}

test("detects when one-click use must fall back to credential setup", () => {
  const modelGroups = managedModelGroups();

  expect(templateRequiresCredentials(templateFixture(), modelGroups)).toBe(
    false,
  );
  expect(
    templateRequiresCredentials(
      templateFixture({
        provider_key_sources: { openai: "managed", anthropic: "user" },
      }),
      modelGroups,
    ),
  ).toBe(true);
});

test("uses the exact provider offering when checking managed-key availability", () => {
  const modelGroups = managedModelGroups();
  modelGroups.push({
    provider: "openrouter",
    provider_label: "OpenRouter",
    models: [
      {
        id: "openai/gpt-5",
        provider: "openrouter",
        display_name: "GPT-5",
        cost: { input: 1, output: 2 },
        supports_managed_key: false,
      },
    ],
  });

  expect(templateRequiresCredentials(templateFixture(), modelGroups)).toBe(
    false,
  );
  expect(
    templateRequiresCredentials(
      templateFixture({
        model_providers: {
          "openai/gpt-5": "openrouter",
          "anthropic/claude-sonnet-4": "anthropic",
        },
      }),
      modelGroups,
    ),
  ).toBe(true);
});

test("uses the live model catalog when checking managed-key availability", () => {
  const modelGroups = managedModelGroups();
  const anthropic = modelGroups[1]?.models[0];
  if (!anthropic) throw new Error("missing Anthropic model fixture");
  anthropic.supports_managed_key = false;

  expect(templateRequiresCredentials(templateFixture(), modelGroups)).toBe(
    true,
  );
  expect(
    templateRequiresCredentials(templateFixture(), modelGroups.slice(0, 1)),
  ).toBe(true);
});

test("searches template identity and description case-insensitively", () => {
  const template = templateFixture();

  expect(templateMatchesQuery(template, " coding ")).toBe(true);
  expect(templateMatchesQuery(template, "OPTIMIZED")).toBe(true);
  expect(templateMatchesQuery(template, "")).toBe(true);
});

test("searches template model, provider, strategy, thinking, and eval configuration", () => {
  const template = templateFixture({
    provider_key_sources: { openai: "managed", anthropic: "user" },
  });

  for (const query of [
    "gpt-5",
    "anthropic",
    "managed dari key",
    "your key",
    "custom",
    "medium",
    "swebench",
  ]) {
    expect(templateMatchesQuery(template, query)).toBe(true);
  }
  expect(templateMatchesQuery(template, "customer support")).toBe(false);
});

test("builds an exact independent router payload from a template", () => {
  const template = templateFixture();
  const input = createRouterInputFromTemplate(template);

  expect(input).toEqual({
    name: "Coding Router",
    enabled_models: ["openai/gpt-5", "anthropic/claude-sonnet-4"],
    model_providers: {
      "openai/gpt-5": "openai",
      "anthropic/claude-sonnet-4": "anthropic",
    },
    provider_keys: {},
    provider_key_sources: { openai: "managed", anthropic: "managed" },
    eval_ids: ["eval_swebench"],
    routing_strategy: "custom",
    custom_config: template.custom_config,
    model_thinking_levels: {
      "openai/gpt-5": ["high"],
      "anthropic/claude-sonnet-4": ["medium"],
    },
    fast_models: ["openai/gpt-5"],
    speculative_routing: false,
    primary_retries: 3,
    model_fallback_enabled: true,
    fallback_requires_different_provider: false,
    personal_oauth_enabled: true,
    personal_oauth_fallback_enabled: false,
  });
  expect(input.enabled_models).not.toBe(template.enabled_models);
  expect(input.model_providers).not.toBe(template.model_providers);
  expect(input.provider_key_sources).not.toBe(template.provider_key_sources);
  expect(input.eval_ids).not.toBe(template.eval_ids);
  expect(input.model_thinking_levels).not.toBe(template.model_thinking_levels);
  expect(input.fast_models).not.toBe(template.fast_models);
});

test("omits absent strategy-specific configuration", () => {
  const input = createRouterInputFromTemplate(
    templateFixture({
      routing_strategy: "slm",
      custom_config: null,
    }),
  );

  expect("custom_config" in input).toBe(false);
});
