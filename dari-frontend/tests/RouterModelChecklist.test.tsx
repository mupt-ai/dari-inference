import { expect, mock, test } from "bun:test";
import React, {
  type ButtonHTMLAttributes,
  type InputHTMLAttributes,
} from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";

import type {
  OrganizationCredential,
  RouterModelGroup,
} from "../src/lib/auth";

mock.module("@/components/ui/button", () => ({
  Button: (props: ButtonHTMLAttributes<HTMLButtonElement>) => <button {...props} />,
}));

mock.module("@/components/EvalFormSections", () => ({
  HelpTooltip: ({ children }: { children: React.ReactNode }) => <>{children}</>,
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

const logo = await import("../src/components/SubscriptionLogo");
mock.module("@/components/SubscriptionLogo", () => logo);

const actualReasoning = await import("../src/lib/reasoning");
mock.module("@/lib/reasoning", () => actualReasoning);

const actualProviderSelection = await import("../src/lib/routerModelProviderSelection");
mock.module("@/lib/routerModelProviderSelection", () => actualProviderSelection);

const actualRouterModels = await import("../src/routes/routerModels");
mock.module("@/routes/routerModels", () => actualRouterModels);

const actualProviderCredentials = await import("../src/lib/routerProviderCredentials");
mock.module("@/lib/routerProviderCredentials", () => actualProviderCredentials);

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
      onProviderSubscriptionChange={() => undefined}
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

const fireworksGroup: RouterModelGroup = {
  provider: "fireworks",
  provider_label: "Fireworks",
  models: [{
    id: "zai-org/glm-5.3",
    provider: "fireworks",
    display_name: "GLM 5.3",
    supported_thinking_levels: ["medium"],
    supports_fast_mode: false,
    supports_managed_key: true,
    cost: { input: 1, cached_input: 0.1, output: 3 },
  }],
};

// Copilot also serves Claude Opus 5, so its plans follow Anthropic's.
const copilotGroup: RouterModelGroup = {
  provider: "github-copilot",
  provider_label: "GitHub Copilot",
  models: [{ ...anthropicGroup.models[0], provider: "github-copilot" }],
};

// An open-weights model on Fireworks that two flat plans also serve.
const kimiModel = {
  id: "moonshotai/kimi-k3",
  display_name: "Kimi K3",
  supported_thinking_levels: ["medium" as const],
  supports_fast_mode: false,
  supports_managed_key: true,
  cost: { input: 1, cached_input: 0.1, output: 4 },
};
const kimiGroups: RouterModelGroup[] = [
  { provider: "opencode-go", provider_label: "OpenCode Go", models: [{ ...kimiModel, provider: "opencode-go" }] },
  { provider: "fireworks", provider_label: "Fireworks", models: [{ ...kimiModel, provider: "fireworks" }] },
  { provider: "github-copilot", provider_label: "GitHub Copilot", models: [{ ...kimiModel, provider: "github-copilot" }] },
];

function renderCredentialEditing(props: {
  value: Record<string, ("medium" | "high")[]>;
  modelProviders: Record<string, string>;
  subscriptionProviders?: string[];
  connectedSubscriptionProviders?: Set<string> | null;
  apiFallbackModels?: string[];
  providerKeyModes?: Record<string, "managed" | "existing">;
  providerCredentialIds?: Record<string, string>;
}) {
  return import("../src/components/RouterModelChecklist").then(({ RouterModelChecklist }) =>
    renderToStaticMarkup(
      <MemoryRouter>
        <RouterModelChecklist
          groups={[...groups, copilotGroup, anthropicGroup, fireworksGroup, ...kimiGroups]}
          value={props.value}
          onChange={() => undefined}
          modelProviders={props.modelProviders}
          onModelProvidersChange={() => undefined}
          credentials={[]}
          providerCredentialIds={props.providerCredentialIds ?? {}}
          providerKeyModes={props.providerKeyModes ?? { anthropic: "managed", fireworks: "managed" }}
          onProviderCredentialChange={() => undefined}
          onProviderKeyModeChange={() => undefined}
          subscriptionProviders={props.subscriptionProviders ?? []}
          connectedSubscriptionProviders={props.connectedSubscriptionProviders ?? null}
          onProviderSubscriptionChange={() => undefined}
          apiFallbackModels={props.apiFallbackModels ?? []}
          onApiFallbackModelChange={() => undefined}
        />
      </MemoryRouter>,
    ),
  );
}

test("offers Subscription only for models with a plan offering", async () => {
  const anthropic = await renderCredentialEditing({
    value: { "anthropic/claude-opus-5": ["high"] },
    modelProviders: { "anthropic/claude-opus-5": "anthropic" },
  });
  const fireworks = await renderCredentialEditing({
    value: { "zai-org/glm-5.3": ["medium"] },
    modelProviders: { "zai-org/glm-5.3": "fireworks" },
  });

  expect(anthropic).toMatch(/aria-pressed="false"[^>]*>Subscription</);
  expect(anthropic).toMatch(/aria-pressed="true"[^>]*>Managed</);
  expect(anthropic).not.toContain("API Fallback");
  expect(anthropic).not.toContain("Claude Opus 5 Plans");
  expect(fireworks).not.toContain(">Subscription<");
  expect(fireworks).toContain(">Saved<");
  expect(fireworks).toContain(">Managed<");
});

test("a subscribed model lists its plans in order and picks its API fallback: None, Managed, or Saved", async () => {
  const subscribed = {
    value: { "anthropic/claude-opus-5": ["high"] as ("high")[] },
    modelProviders: { "anthropic/claude-opus-5": "anthropic" },
    subscriptionProviders: ["anthropic"],
  };
  const notConnected = await renderCredentialEditing({
    ...subscribed,
    connectedSubscriptionProviders: new Set(),
  });
  const connected = await renderCredentialEditing({
    ...subscribed,
    connectedSubscriptionProviders: new Set(["anthropic"]),
    apiFallbackModels: ["anthropic/claude-opus-5"],
    providerKeyModes: { anthropic: "existing" },
  });
  const noFallbackMissingSavedKey = await renderCredentialEditing({
    ...subscribed,
    connectedSubscriptionProviders: new Set(["anthropic"]),
    providerKeyModes: { anthropic: "existing" },
  });
  const noFallbackWithSavedKey = await renderCredentialEditing({
    ...subscribed,
    connectedSubscriptionProviders: new Set(["anthropic"]),
    providerKeyModes: { anthropic: "existing" },
    providerCredentialIds: { anthropic: "cred_anthropic" },
  });

  expect(notConnected).toMatch(/aria-pressed="true"[^>]*>Subscription</);
  expect(notConnected).toContain('aria-label="Claude Opus 5 API Fallback"');
  expect(notConnected).not.toContain("API Fallback Credential");
  // The maker's plan first, then the other plans that offer the model.
  expect(notConnected).toMatch(
    /aria-label="Claude Opus 5 Plans".*Claude Code<\/li>.*GitHub Copilot<\/li><\/ol>/,
  );
  expect(notConnected).toContain("Claude Code plans only serve Claude Code.");
  expect(notConnected).toContain("You have no plan connected that serves this model.");
  expect(notConnected).toContain('href="/credentials"');
  expect(notConnected).toMatch(/aria-pressed="true"[^>]*>None</);
  expect(notConnected).toContain("pauses until a plan is");
  expect(notConnected).not.toContain("Saved Credential");

  expect(connected).not.toContain("no plan connected");
  expect(connected).toMatch(/aria-pressed="false"[^>]*>None</);
  expect(connected).toMatch(/aria-pressed="true"[^>]*>Saved</);
  // The fallback credential is the subscription provider's own saved key.
  expect(connected).toContain('aria-label="Claude Opus 5 Saved Credential"');

  // With None, a required saved key stays pickable until one is chosen, so
  // save is never blocked by a hidden control.
  expect(noFallbackMissingSavedKey).toMatch(/aria-pressed="true"[^>]*>None</);
  expect(noFallbackMissingSavedKey).toContain('aria-label="Claude Opus 5 Saved Credential"');
  expect(noFallbackWithSavedKey).toMatch(/aria-pressed="true"[^>]*>None</);
  expect(noFallbackWithSavedKey).not.toContain("Saved Credential");
});

test("Subscription keeps a model on its own provider and tries the plans that offer it", async () => {
  const markup = await renderCredentialEditing({
    value: { "moonshotai/kimi-k3": ["medium"] },
    modelProviders: { "moonshotai/kimi-k3": "fireworks" },
    subscriptionProviders: ["fireworks"],
    connectedSubscriptionProviders: new Set(["opencode-go"]),
  });

  expect(markup).toMatch(/aria-pressed="true"[^>]*>Subscription</);
  expect(markup).toMatch(
    /aria-label="Kimi K3 Plans".*OpenCode Go<\/li>.*GitHub Copilot<\/li><\/ol>/,
  );
  expect(markup).not.toContain("no plan connected");
  // Fireworks has its own key, so the API fallback still applies.
  expect(markup).toContain('aria-label="Kimi K3 API Fallback"');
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
