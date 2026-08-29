import { expect, mock, test } from "bun:test";
import React, {
  type ButtonHTMLAttributes,
  type InputHTMLAttributes,
} from "react";
import { renderToStaticMarkup } from "react-dom/server";

import type {
  OrganizationCredential,
  RouterModelGroup,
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
