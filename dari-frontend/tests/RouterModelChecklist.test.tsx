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
      maker: "OpenAI",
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
      maker: "OpenAI",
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

test("renders the saved key picker on its own row for a Key model", async () => {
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
      onProviderCredentialChange={() => undefined}
      modelSources={{ "openai/gpt-5.6-terra": ["key"] }}
      onModelSourcesChange={() => undefined}
    />,
  );

  expect(markup).not.toContain("<table");
  expect(markup).not.toContain("API Credential");
  expect(markup).not.toContain(">Saved<");
  // OpenRouter has no managed key, so Managed is not offered.
  expect(markup).not.toContain("Add Managed to GPT-5.6 Terra");
  expect(markup).toContain('aria-label="Add Plan to GPT-5.6 Terra"');
  expect(markup).toContain("Saved Credential");
  expect(markup).toContain('aria-label="GPT-5.6 Terra Saved Credential"');
  expect(markup).toContain("Router Key · OpenRouter");
  // Two offerings: the provider is its own choice.
  expect(markup).toMatch(/aria-label="Provider for GPT-5.6 Terra".*aria-pressed="true"[^>]*>OpenRouter</);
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
    maker: "Anthropic",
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
    maker: "Z.ai",
    provider: "fireworks",
    display_name: "GLM 5.3",
    supported_thinking_levels: ["medium"],
    supports_fast_mode: false,
    supports_managed_key: true,
    cost: { input: 1, cached_input: 0.1, output: 3 },
  }],
};

// An open-weights model on Fireworks that two flat plans also serve.
const kimiModel = {
  id: "moonshotai/kimi-k3",
  maker: "Moonshot AI",
  display_name: "Kimi K3",
  supported_thinking_levels: ["medium" as const],
  supports_fast_mode: false,
  supports_managed_key: true,
  cost: { input: 1, cached_input: 0.1, output: 4 },
};
const kimiGroups: RouterModelGroup[] = [
  { provider: "opencode-go", provider_label: "OpenCode Go", models: [{ ...kimiModel, provider: "opencode-go" }] },
  { provider: "fireworks", provider_label: "Fireworks", models: [{ ...kimiModel, provider: "fireworks" }] },
  { provider: "vercel-token-pass", provider_label: "Vercel Token Pass", models: [{ ...kimiModel, provider: "vercel-token-pass" }] },
];

type Source = "plan" | "reset" | "key" | "managed";

function renderCredentialEditing(props: {
  value: Record<string, ("medium" | "high")[]>;
  modelProviders: Record<string, string>;
  modelSources?: Record<string, Source[]>;
  providerCredentialIds?: Record<string, string>;
}) {
  return import("../src/components/RouterModelChecklist").then(({ RouterModelChecklist }) =>
    renderToStaticMarkup(
      <MemoryRouter>
        <RouterModelChecklist
          groups={[...groups, anthropicGroup, fireworksGroup, ...kimiGroups]}
          value={props.value}
          onChange={() => undefined}
          modelProviders={props.modelProviders}
          onModelProvidersChange={() => undefined}
          credentials={[]}
          providerCredentialIds={props.providerCredentialIds ?? {}}
          onProviderCredentialChange={() => undefined}
          modelSources={props.modelSources}
          onModelSourcesChange={() => undefined}
        />
      </MemoryRouter>,
    ),
  );
}

test("a model defaults to Plan; the saved key picker shows once a model lists Key", async () => {
  const markup = await renderCredentialEditing({
    value: { "anthropic/claude-opus-5": ["high"] },
    modelProviders: { "anthropic/claude-opus-5": "anthropic" },
  });
  const withKey = await renderCredentialEditing({
    value: { "anthropic/claude-opus-5": ["high"] },
    modelProviders: { "anthropic/claude-opus-5": "anthropic" },
    modelSources: { "anthropic/claude-opus-5": ["plan", "key"] },
  });

  expect(markup).toContain('aria-label="Claude Opus 5 Sources"');
  expect(markup).toContain('aria-label="Remove Plan from Claude Opus 5"');
  expect(markup).toContain('aria-label="Add Key to Claude Opus 5"');
  expect(markup).toContain('aria-label="Add Managed to Claude Opus 5"');
  expect(markup).not.toContain("Swap");
  expect(markup).toContain("Claude Code plans only serve Claude Code.");
  expect(markup).not.toContain("Saved Credential");
  expect(markup).not.toContain("Nothing serves this model");
  expect(withKey).toContain('aria-label="Claude Opus 5 Saved Credential"');
  expect(withKey).toContain('aria-label="Swap Plan and Key for Claude Opus 5"');
});

test("a model no plan serves defaults to Key and offers no Plan", async () => {
  const markup = await renderCredentialEditing({
    value: { "zai-org/glm-5.3": ["medium"] },
    modelProviders: { "zai-org/glm-5.3": "fireworks" },
  });

  expect(markup).toContain('aria-label="Remove Key from GLM 5.3"');
  expect(markup).toContain('aria-label="Add Managed to GLM 5.3"');
  expect(markup).not.toContain('aria-label="Add Plan to GLM 5.3"');
});

test("notes a model whose sources cannot serve it", async () => {
  const note = async (
    model: string,
    provider: string,
    sources: Source[],
    providerCredentialIds?: Record<string, string>,
  ) => {
    const markup = await renderCredentialEditing({
      value: { [model]: ["medium"] },
      modelProviders: { [model]: provider },
      modelSources: { [model]: sources },
      providerCredentialIds,
    });
    return markup.match(/Nothing serves this model\.[^<]*/)?.[0] ?? null;
  };

  expect(await note("anthropic/claude-opus-5", "anthropic", [], { anthropic: "cred_anthropic" })).toBe(
    "Nothing serves this model. Add Plan, Key, or Managed.",
  );
  // No saved key yet, so Key is not suggested.
  expect(await note("anthropic/claude-opus-5", "anthropic", [])).toBe(
    "Nothing serves this model. Add Plan or Managed.",
  );
  // No plan kind offers GLM.
  expect(await note("zai-org/glm-5.3", "fireworks", ["plan"])).toBe(
    "Nothing serves this model. Add Managed.",
  );
  expect(await note("anthropic/claude-opus-5", "anthropic", ["key"])).toBe(
    "Nothing serves this model. Choose a saved key.",
  );
  // OpenCode Go has no key, saved or managed.
  expect(await note("moonshotai/kimi-k3", "opencode-go", ["key"])).toBe(
    "Nothing serves this model. Add Plan.",
  );
  expect(await note("moonshotai/kimi-k3", "fireworks", ["plan", "key"])).toBeNull();
  expect(await note("anthropic/claude-opus-5", "anthropic", ["managed"])).toBeNull();
  expect(await note("anthropic/claude-opus-5", "anthropic", ["key"], { anthropic: "cred_anthropic" })).toBeNull();
});

function editorControls(name: string, sources: Source[], edits: Source[][], offered?: ("plan" | "key" | "managed")[]) {
  return import("../src/components/RouterModelChecklist").then(({ ModelSourcesEditor }) => {
    const found: Record<string, { checked?: boolean; onClick?: () => void; onChange?: () => void }> = {};
    const visit = (node: unknown): void => {
      if (Array.isArray(node)) return node.forEach(visit);
      if (!node || typeof node !== "object" || !("props" in node)) return;
      const props = (node as { props: Record<string, unknown> }).props;
      if (typeof props["aria-label"] === "string") found[props["aria-label"]] = props as never;
      visit(props.children);
    };
    visit(ModelSourcesEditor({ name, sources, offered, onChange: (next) => edits.push(next) }));
    return found;
  });
}

test("the sources editor adds and removes Plan, Key, and Managed", async () => {
  const edits: Source[][] = [];
  const planOnly = await editorControls("Kimi K3", ["plan"], edits);
  expect(Object.keys(planOnly).filter((label) => label.startsWith("Add")).sort()).toEqual([
    "Add Key to Kimi K3",
    "Add Managed to Kimi K3",
  ]);
  planOnly["Add Key to Kimi K3"]!.onClick!();
  planOnly["Add Managed to Kimi K3"]!.onClick!();
  planOnly["Remove Plan from Kimi K3"]!.onClick!();
  // A provider without managed keys does not offer Managed.
  const noManaged = await editorControls("Kimi K3", [], edits, ["plan", "key"]);
  expect(noManaged["Add Managed to Kimi K3"]).toBeUndefined();
  noManaged["Add Plan to Kimi K3"]!.onClick!();

  expect(edits).toEqual([["plan", "key"], ["plan", "managed"], [], ["plan"]]);
});

test("the sources editor reorders Key and Managed", async () => {
  const edits: Source[][] = [];
  const all = await editorControls("GPT", ["plan", "reset", "key", "managed"], edits);
  all["Swap Key and Managed for GPT"]!.onClick!();
  all["Swap Plan and Key for GPT"]!.onClick!();
  const keyFirst = await editorControls("GPT", ["key", "managed"], edits);
  keyFirst["Swap Key and Managed for GPT"]!.onClick!();

  expect(edits).toEqual([
    ["plan", "reset", "managed", "key"],
    ["key", "plan", "reset", "managed"],
    ["managed", "key"],
  ]);
});

test("Use Banked Resets keeps reset right after Plan", async () => {
  const edits: Source[][] = [];
  const off = await editorControls("GPT", ["key", "plan"], edits);
  expect(off["Use Banked Resets for GPT"]!.checked).toBe(false);
  off["Use Banked Resets for GPT"]!.onChange!();

  const on = await editorControls("GPT", ["plan", "reset", "managed"], edits);
  expect(on["Use Banked Resets for GPT"]!.checked).toBe(true);
  on["Use Banked Resets for GPT"]!.onChange!();
  on["Swap Plan and Managed for GPT"]!.onClick!();
  on["Remove Plan from GPT"]!.onClick!();
  on["Remove Managed from GPT"]!.onClick!();

  // The switch exists only while Plan is listed.
  expect((await editorControls("GPT", ["key"], edits))["Use Banked Resets for GPT"]).toBeUndefined();
  expect(edits).toEqual([
    ["key", "plan", "reset"],
    ["plan", "managed"],
    ["managed", "plan", "reset"],
    ["managed"],
    ["plan", "reset"],
  ]);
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
