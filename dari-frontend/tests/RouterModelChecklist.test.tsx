import { expect, mock, test } from "bun:test";
import React, {
  type ButtonHTMLAttributes,
  type InputHTMLAttributes,
} from "react";
import { renderToStaticMarkup } from "react-dom/server";

import type {
  OrganizationCredential,
  RouterModelGroup,
  SubscriptionFallbackModel,
} from "../src/lib/auth";

mock.module("@/components/ui/button", () => ({
  Button: (props: ButtonHTMLAttributes<HTMLButtonElement>) => <button {...props} />,
}));

mock.module("@/components/ui/confirm-dialog", () => ({
  ConfirmDialog: () => null,
}));

mock.module("@/components/ui/dialog-classes", () => ({
  DIALOG_CONTENT_CLASS: "",
  DIALOG_OVERLAY_CLASS: "",
}));

mock.module("@/components/ui/dropdown-menu", () => ({
  DropdownMenu: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  DropdownMenuTrigger: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  DropdownMenuContent: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  DropdownMenuItem: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  DropdownMenuSeparator: () => null,
}));

mock.module("@/components/ui/tooltip", () => ({
  TooltipProvider: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  Tooltip: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  TooltipTrigger: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  TooltipContent: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));

mock.module("@/components/ui/checkbox", () => ({
  Checkbox: (props: InputHTMLAttributes<HTMLInputElement>) => (
    <input type="checkbox" {...props} />
  ),
}));

mock.module("@/components/ui/input", () => ({
  Input: (props: InputHTMLAttributes<HTMLInputElement>) => <input {...props} />,
}));

mock.module("@/components/ui/dropdown-select", () => ({
  DropdownSelect: ({
    ariaLabel,
    options,
  }: {
    ariaLabel: string;
    options: { value: string; label: React.ReactNode }[];
  }) => (
    <button type="button" aria-label={ariaLabel}>
      {options.map((option) => option.label)}
    </button>
  ),
}));

const utils = await import("../src/lib/utils");
mock.module("@/lib/utils", () => utils);

const actualReasoning = await import("../src/lib/reasoning");
mock.module("@/lib/reasoning", () => actualReasoning);

const actualProviderSelection = await import("../src/lib/routerModelProviderSelection");
mock.module("@/lib/routerModelProviderSelection", () => actualProviderSelection);

const actualRouterModels = await import("../src/routes/routerModels");
mock.module("@/routes/routerModels", () => actualRouterModels);

const groups: RouterModelGroup[] = [
  {
    provider: "openai",
    provider_label: "OpenAI",
    models: [{
      id: "openai/gpt-5.6-terra",
      provider: "openai",
      display_name: "GPT-5.6 Terra",
      supported_thinking_levels: ["medium", "high", "max"],
      supports_fast_mode: true,
      cost: { input: 2.5, cached_input: 0.25, output: 15 },
      fast_mode_cost: { input: 5, cached_input: 0.5, output: 30 },
    }],
  },
  {
    provider: "openrouter",
    provider_label: "OpenRouter",
    models: [{
      id: "openai/gpt-5.6-terra",
      provider: "openrouter",
      display_name: "GPT-5.6 Terra",
      supported_thinking_levels: ["high"],
      supports_fast_mode: false,
      context_window: 100_000,
      cost: { input: 3, cached_input: 0.3, output: 18 },
    }],
  },
];

const openRouterCredential: OrganizationCredential = {
  id: "cred_openrouter",
  name: "PROVIDER_OPENROUTER_123",
  label: "Router Key",
  provider: "openrouter",
  auth_scheme: "api_key",
  safe_metadata: {},
  payload_version: 1,
  credential_kind: "secret",
  credential_scope: "organization",
  owner_user_id: null,
  oauth_provider: null,
  created_by_user_id: "usr_owner",
  updated_by_user_id: "usr_owner",
  created_at: "2026-08-26T00:00:00Z",
  updated_at: "2026-08-26T00:00:00Z",
  last_used_at: null,
  deleted_at: null,
};

test("renders saved credential selection on its own row", async () => {
  const { RouterModelChecklist } = await import("../src/components/RouterModelChecklist");
  const markup = renderToStaticMarkup(
    <RouterModelChecklist
      groups={groups}
      value={{ "openai/gpt-5.6-terra": ["high"] }}
      onChange={() => undefined}
      modelProviders={{ "openai/gpt-5.6-terra": "openrouter" }}
      onModelProvidersChange={() => undefined}
      credentials={[openRouterCredential]}
      providerCredentialIds={{ openrouter: openRouterCredential.id }}
      providerKeyModes={{ openrouter: "existing" }}
      onProviderCredentialChange={() => undefined}
      onProviderKeyModeChange={() => undefined}
    />,
  );

  expect(markup).not.toContain("<table");
  expect(markup).toContain("Credential Source");
  expect(markup).toContain("Managed");
  expect(markup).toContain(">Saved<");
  expect(markup).toContain("Saved Credential");
  expect(markup).toContain('aria-label="GPT-5.6 Terra Saved Credential"');
  expect(markup).toContain("Router Key · OpenRouter");
  expect(markup).not.toContain("Execution Provider");
  expect(markup).not.toContain('aria-label="Provider for GPT-5.6 Terra"');
  expect(markup).toContain('aria-pressed="true"');
  expect(markup).toContain("$3<span class=\"mx-1 text-muted-foreground/60\">·</span>$18<span class=\"ml-1 text-muted-foreground/60\">/M</span>");
  expect(markup).toContain("Cached Input: $0.3 /M");
});

test("renders an empty model box without a duplicate add action", async () => {
  const { RouterModelChecklist } = await import("../src/components/RouterModelChecklist");
  const markup = renderToStaticMarkup(
    <RouterModelChecklist
      groups={groups}
      value={{}}
      onChange={() => undefined}
    />,
  );

  expect(markup.match(/>Add Models</g)).toHaveLength(1);
  expect(markup).toContain("No Models Selected");
  expect(markup).toContain("Add models that this router can choose from.");
});

const anthropicGroup: RouterModelGroup = {
  provider: "anthropic",
  provider_label: "Anthropic",
  models: [{
    id: "anthropic/claude-opus-5",
    provider: "anthropic",
    display_name: "Claude Opus 5",
    supported_thinking_levels: ["medium", "high"],
    default_thinking_level: "medium",
    supports_fast_mode: false,
    supports_managed_key: true,
    cost: { input: 5, cached_input: 0.5, output: 25 },
  }],
};

const bedrockClaudeGroup: RouterModelGroup = {
  provider: "amazon-bedrock",
  provider_label: "Amazon Bedrock",
  models: [{
    id: "anthropic/claude-opus-5",
    provider: "amazon-bedrock",
    display_name: "Claude Opus 5",
    supported_thinking_levels: ["medium", "high"],
    default_thinking_level: "medium",
    supports_fast_mode: false,
    supports_managed_key: false,
    cost: { input: 5, cached_input: 0.5, output: 25 },
  }],
};

test("nests a collapsible subscription fallback under matching model cards only", async () => {
  const { RouterModelChecklist } = await import("../src/components/RouterModelChecklist");
  const groupsWithAnthropic = [...groups, anthropicGroup];
  const value = {
    "openai/gpt-5.6-terra": ["high"] as const,
    "anthropic/claude-opus-5": ["high"] as const,
  };
  const withNodes = renderToStaticMarkup(
    <RouterModelChecklist
      groups={groupsWithAnthropic}
      value={{ ...value }}
      onChange={() => undefined}
      subscriptionFallbackModels={{}}
      onSubscriptionFallbackModelsChange={() => undefined}
    />,
  );
  const withoutNodes = renderToStaticMarkup(
    <RouterModelChecklist
      groups={groupsWithAnthropic}
      value={{ ...value }}
      onChange={() => undefined}
    />,
  );

  expect(withNodes).toContain("<details");
  expect(withNodes).toContain("When OpenAI Is Exhausted");
  expect(withNodes).toContain("When Anthropic Is Exhausted");
  expect(withNodes).toContain("OpenAI Subscription Fallback Model");
  expect(withNodes).toContain("Anthropic Subscription Fallback Model");
  expect(withNodes.match(/No Fallback Model/g)?.length).toBe(2);
  expect(withoutNodes).not.toContain("When OpenAI Is Exhausted");
  expect(withoutNodes).not.toContain("When Anthropic Is Exhausted");
});

test("fallback model picker lists model names without execution providers", async () => {
  const { RouterModelChecklist } = await import("../src/components/RouterModelChecklist");
  const markup = renderToStaticMarkup(
    <RouterModelChecklist
      groups={[...groups, anthropicGroup, bedrockClaudeGroup]}
      value={{
        "openai/gpt-5.6-terra": ["high"],
        "anthropic/claude-opus-5": ["high"],
      }}
      onChange={() => undefined}
      modelProviders={{ "anthropic/claude-opus-5": "anthropic" }}
      subscriptionFallbackModels={{}}
      onSubscriptionFallbackModelsChange={() => undefined}
    />,
  );

  const picker = markup.slice(
    markup.indexOf("Anthropic Subscription Fallback Model"),
  );
  expect(picker).toContain("GPT-5.6 Terra");
  expect(picker).toContain("Claude Opus 5");
  expect(picker).not.toContain("· Amazon Bedrock");
  expect(picker).not.toContain("· OpenAI");
  expect(picker).not.toContain("· OpenRouter");
});

test("a configured fallback exposes one thinking level, Fast Mode, and its own credential source", async () => {
  const { RouterModelChecklist } = await import("../src/components/RouterModelChecklist");
  const render = (fallbacks: Record<string, SubscriptionFallbackModel>) => renderToStaticMarkup(
    <RouterModelChecklist
      groups={[...groups, anthropicGroup]}
      value={{ "anthropic/claude-opus-5": ["high"] }}
      onChange={() => undefined}
      modelProviders={{ "anthropic/claude-opus-5": "anthropic" }}
      onModelProvidersChange={() => undefined}
      credentials={[]}
      providerCredentialIds={{}}
      providerKeyModes={{ anthropic: "managed", openai: "managed" }}
      onProviderCredentialChange={() => undefined}
      onProviderKeyModeChange={() => undefined}
      subscriptionFallbackModels={fallbacks}
      onSubscriptionFallbackModelsChange={() => undefined}
    />,
  );

  const configured = render({
    "anthropic/claude-opus-5": {
      model: "openai/gpt-5.6-terra",
      provider: "openai",
      thinking_level: "high",
      fast_mode: true,
    },
  });
  // The summary line reads the chosen model and its single level.
  expect(configured).toContain("GPT-5.6 Terra");
  expect(configured).toContain("High");
  expect(configured).toContain(" · Fast");
  expect(configured).toContain('aria-label="Thinking Level for GPT-5.6 Terra Fallback"');
  expect(configured).toContain('aria-label="Disable Fast Mode for GPT-5.6 Terra Fallback"');
  // OpenAI has no enabled model, so the fallback carries its own credential.
  expect(configured).toContain("Fallback Credential Source");
  expect(configured).toContain('aria-label="Clear Anthropic Subscription Fallback Model"');

  const empty = render({});
  expect(empty).not.toContain("Fallback Credential Source");
  expect(empty).not.toContain("Thinking Level for");
});

test("surfaces an unavailable saved provider binding with repair controls", async () => {
  const { RouterModelChecklist } = await import("../src/components/RouterModelChecklist");
  const markup = renderToStaticMarkup(
    <RouterModelChecklist
      groups={groups}
      value={{ "openai/gpt-5.6-terra": ["high"] }}
      onChange={() => undefined}
      modelProviders={{ "openai/gpt-5.6-terra": "missing-provider" }}
      onModelProvidersChange={() => undefined}
    />,
  );

  expect(markup).toContain("Saved provider “missing-provider” is unavailable");
  expect(markup).toContain('aria-label="Provider for GPT-5.6 Terra"');
});

test("swaps compact pricing and Fast Mode state", async () => {
  const { RouterModelChecklist } = await import("../src/components/RouterModelChecklist");
  const render = (fastModels: string[]): string => renderToStaticMarkup(
    <RouterModelChecklist
      groups={groups}
      value={{ "openai/gpt-5.6-terra": ["medium", "high", "max"] }}
      onChange={() => undefined}
      fastModels={fastModels}
      onFastModelsChange={() => undefined}
    />,
  );
  const standard = render([]);
  const fast = render(["openai/gpt-5.6-terra"]);

  expect(fast).toContain('aria-label="Disable Fast Mode for GPT-5.6 Terra"');
  expect(fast).toContain("$5<span class=\"mx-1 text-muted-foreground/60\">·</span>$30<span class=\"ml-1 text-muted-foreground/60\">/M</span>");
  expect(fast).toContain("Cached Input: $0.5 /M");
  expect(standard).toContain('aria-label="Enable Fast Mode for GPT-5.6 Terra"');
  expect(standard).toContain("$2.5<span class=\"mx-1 text-muted-foreground/60\">·</span>$15<span class=\"ml-1 text-muted-foreground/60\">/M</span>");
  expect(standard).toContain("Cached Input: $0.25 /M");
});

test("read-only catalog rendering without selection value shows all models", async () => {
  const { RouterModelChecklist } = await import("../src/components/RouterModelChecklist");
  const markup = renderToStaticMarkup(
    <RouterModelChecklist groups={groups} readonly />,
  );

  expect(markup).toContain("GPT-5.6 Terra");
  expect(markup).toContain("Medium, High, Max");
  expect(markup).toContain("Fast Mode");
  expect(markup).toContain("Supported");
  expect(markup).not.toContain("No Models Selected");
  expect(markup).not.toContain(">None<");
  expect(markup).not.toContain(">Disabled<");
});

test("saved models missing from the catalog remain visible and removable", async () => {
  const { RouterModelChecklist } = await import("../src/components/RouterModelChecklist");
  const markup = renderToStaticMarkup(
    <RouterModelChecklist
      groups={groups}
      value={{ "removed/legacy-model": ["high"] }}
      onChange={() => undefined}
      modelProviders={{ "removed/legacy-model": "removed" }}
      onModelProvidersChange={() => undefined}
    />,
  );

  expect(markup).toContain("removed/legacy-model");
  expect(markup).toContain("This saved model is no longer available in the catalog");
  expect(markup).toContain('aria-label="Remove legacy-model"');
});

test("an unavailable binding with one offering exposes a repair action", async () => {
  const { RouterModelChecklist } = await import("../src/components/RouterModelChecklist");
  const markup = renderToStaticMarkup(
    <RouterModelChecklist
      groups={[groups[0]!]}
      value={{ "openai/gpt-5.6-terra": ["high"] }}
      onChange={() => undefined}
      modelProviders={{ "openai/gpt-5.6-terra": "missing-provider" }}
      onModelProvidersChange={() => undefined}
    />,
  );

  expect(markup).toContain('aria-label="Provider for GPT-5.6 Terra"');
  expect(markup).toContain("OpenAI");
});

test("saving disables enabled-model card controls", async () => {
  const { RouterModelChecklist } = await import("../src/components/RouterModelChecklist");
  const props = {
    groups,
    value: { "openai/gpt-5.6-terra": ["high"] as const },
    onChange: () => undefined,
    fastModels: ["openai/gpt-5.6-terra"],
    onFastModelsChange: () => undefined,
  };
  const enabled = renderToStaticMarkup(<RouterModelChecklist {...props} />);
  const saving = renderToStaticMarkup(<RouterModelChecklist {...props} disabled />);

  expect(saving).toMatch(/aria-label="Remove GPT-5.6 Terra"[^>]* disabled=""/);
  expect(saving).toMatch(/aria-label="Thinking Levels for GPT-5.6 Terra"[\s\S]*?disabled=""/);
  expect(saving).toContain('disabled="" aria-label="Disable Fast Mode for GPT-5.6 Terra"');
  expect(enabled).not.toMatch(/aria-label="Remove GPT-5.6 Terra"[^>]* disabled=""/);
  expect(enabled).not.toContain('disabled="" aria-label="Disable Fast Mode for GPT-5.6 Terra"');
});

test("pricing and remove controls have model-specific accessible names", async () => {
  const { RouterModelChecklist } = await import("../src/components/RouterModelChecklist");
  const markup = renderToStaticMarkup(
    <RouterModelChecklist
      groups={groups}
      value={{ "openai/gpt-5.6-terra": ["high"] }}
      onChange={() => undefined}
    />,
  );

  expect(markup).toContain('aria-label="Pricing Details for GPT-5.6 Terra"');
  expect(markup).toContain('aria-label="Remove GPT-5.6 Terra"');
});

test("read-only rendering omits edit affordances", async () => {
  const { RouterModelChecklist } = await import("../src/components/RouterModelChecklist");
  const markup = renderToStaticMarkup(
    <RouterModelChecklist
      groups={groups}
      value={{ "openai/gpt-5.6-terra": ["high"] }}
      modelProviders={{ "openai/gpt-5.6-terra": "openai" }}
      readonly
    />,
  );

  expect(markup).not.toContain("Add Models");
  expect(markup).not.toContain("Remove");
  expect(markup).not.toContain("Bulk Actions");
  expect(markup).toContain("High");
  expect(markup).toContain("Fast Mode");
  expect(markup).toContain("Disabled");
  expect(markup).not.toContain("Supported");
  expect(markup).toContain("Provider");
  expect(markup).toContain("OpenAI");
});
