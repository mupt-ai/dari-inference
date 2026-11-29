import { execFileSync } from "node:child_process";

import {
  expect,
  test,
  type APIRequestContext,
  type Locator,
  type Page,
} from "@playwright/test";

type BrowserSession = {
  access_token: string;
  expires_at: number;
  expires_in: number;
  refresh_token: string;
  token_type: string;
  user: Record<string, unknown>;
};

type BootstrappedUser = {
  organizations: Array<{ id: string }>;
};

type Router = {
  id: string;
  name: string;
};

type ToolSkillEvent = {
  event_type: "tool_call";
  tool_call_id: string;
  exchange_context_hash: string;
  capability_id: string;
  observed_name: string;
  evidence_source: "model_tool_call";
  ordinal: number;
};

type ToolResultObservation = {
  tool_call_id: string;
  exchange_context_hash: string;
  ordinal: number;
};

const apiURL = requiredEnv("BROWSER_TEST_API_URL");
const authURL = requiredEnv("BROWSER_TEST_AUTH_URL");
const supabaseURL = requiredEnv("BROWSER_TEST_SUPABASE_URL");

test("setup guide leads with the agent commands and links to the plans", async ({ page, request }) => {
  const session = await createSession(request, "onboarding");
  await bootstrapUser(request, session.access_token);
  const storageKey = `sb-${new URL(supabaseURL).hostname.split(".")[0]}-auth-token`;
  await page.addInitScript(
    ({ key, value }) => window.localStorage.setItem(key, JSON.stringify(value)),
    { key: storageKey, value: session },
  );
  await page.goto("/routers");
  const dialog = page.getByRole("dialog", { name: "Run Your Coding Agent Through Dari" });
  await expect(dialog.locator("code").first()).toContainText("install.sh | bash");
  await expect(dialog.locator("code").last()).toHaveText("dari claude");
  await dialog.getByRole("button", { name: "Codex", exact: true }).click();
  await expect(dialog.locator("code").last()).toHaveText("dari codex");
  await dialog.getByRole("button", { name: "Copy Agent Setup" }).click();
  await expect(dialog.getByRole("status")).toHaveText("Setup copied");
  await expect(dialog.getByRole("heading", { name: "Gateway" })).toBeVisible();
  await expect(dialog.getByRole("heading", { name: "Autorouting" })).toBeVisible();
  await expect(dialog.getByRole("link", { name: "API Keys" })).toHaveAttribute("href", "/api-keys");
  await page.screenshot({ path: "browser-test-results/setup-guide-desktop.png" });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(dialog.getByRole("button", { name: "Copy Agent Setup" })).toBeInViewport();
  await page.screenshot({ path: "browser-test-results/setup-guide-mobile.png" });
  await page.setViewportSize({ width: 1280, height: 720 });

  // Following a plan's link closes the guide for good.
  await dialog.getByRole("link", { name: "Subscriptions & Keys" }).click();
  await expect(page).toHaveURL(/\/credentials$/);
  await expect(dialog).toHaveCount(0);
  await page.goto("/routers");
  await expect(page.getByRole("heading", { name: "Routers", exact: true })).toBeVisible();
  await expect(dialog).toHaveCount(0);
});

test("creates and edits a router", async ({ page, request }) => {
  const session = await createSession(request, "router");
  const bootstrapped = await bootstrapUser(request, session.access_token);
  const organizationId = bootstrapped.organizations[0]!.id;
  await signIn(page, session);

  await page.goto("/routers/new");
  await expect(page.getByRole("heading", { name: "Create Router" })).toBeVisible();
  const presets = page.getByRole("group", { name: "Suggested Models" });
  await expect(presets.getByRole("button", { name: /^Default/ })).toHaveAttribute("aria-pressed", "true");
  await presets.getByRole("button", { name: /^Codex/ }).click();
  await expect(presets.getByRole("button", { name: /^Codex/ })).toHaveAttribute("aria-pressed", "true");
  await presets.getByRole("button", { name: /^Claude/ }).click();
  await expect(presets.getByRole("button", { name: /^Claude/ })).toHaveAttribute("aria-pressed", "true");
  await presets.getByRole("button", { name: /^Default/ }).click();
  await page.screenshot({ path: "browser-test-results/shared-model-presets.png" });

  await page.getByRole("button", { name: "Add Models" }).first().click();
  await page.getByRole("searchbox", { name: "Search Models" }).fill("Kimi K3");
  await page.getByRole("checkbox", { name: "Select Kimi K3" }).check();
  await page.getByRole("button", { name: "Add Selected Models" }).click();
  await page.getByRole("button", { name: "Next" }).click();
  await expect(page.getByText("Step 2 of 3: Routing")).toBeVisible();
  await page.getByRole("button", { name: "Next" }).click();
  await expect(page.getByText("Step 3 of 3: Finish")).toBeVisible();
  await expect(page.getByText("Advanced Settings")).toBeVisible();
  await expect(page.getByText("Primary Retries")).toBeHidden();
  await page.getByText("Advanced Settings", { exact: true }).click();
  const longContext = page.getByRole("group", { name: "Allow Long Context About Long Context", exact: true });
  await expect(longContext.getByRole("button", { name: "Disabled", exact: true })).toHaveAttribute("aria-pressed", "true");
  await longContext.getByRole("button", { name: "Enabled", exact: true }).click();
  await page.screenshot({ path: "browser-test-results/long-context-opt-in.png" });
  const sessionPinning = page.getByRole("group", { name: /^Pin Model Per Session/ });
  await expect(sessionPinning.getByRole("button", { name: "Disabled", exact: true })).toHaveAttribute("aria-pressed", "true");
  await sessionPinning.getByRole("button", { name: "Enabled", exact: true }).click();

  await page.getByLabel("Router Name").fill("Browser Smoke Router");
  await page.getByRole("button", { name: "Create" }).click();
  await expect(page).toHaveURL(/\/routers\/rtr_[^/]+$/);
  await expect(
    page.getByRole("heading", { name: "Browser Smoke Router" }),
  ).toBeVisible();

  await expect(page.getByRole("button", { name: "Evals", exact: true })).toHaveCount(0);
  const routerId = new URL(page.url()).pathname.split("/").pop()!;
  const sessionPinningSetting = async () => {
    const response = await request.get(
      `${apiURL}/v1/organizations/${organizationId}/routers/${routerId}`,
      { headers: authHeaders(session.access_token) },
    );
    expect(response.status()).toBe(200);
    return ((await response.json()) as { session_pinning: boolean }).session_pinning;
  };
  expect(await sessionPinningSetting()).toBe(true);

  await page.getByPlaceholder("Router Name").fill("Browser Smoke Router Edited");
  await page.getByRole("button", { name: "Routing", exact: true }).click();
  await page.getByText("Advanced Settings", { exact: true }).click();
  await expect(longContext.getByRole("button", { name: "Enabled", exact: true })).toHaveAttribute("aria-pressed", "true");
  await longContext.getByRole("button", { name: "Disabled", exact: true }).click();
  await expect(sessionPinning.getByRole("button", { name: "Enabled", exact: true })).toHaveAttribute("aria-pressed", "true");
  await sessionPinning.getByRole("button", { name: "Disabled", exact: true }).click();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(
    page.getByRole("heading", { name: "Browser Smoke Router Edited" }),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: "Save" })).toHaveCount(0);
  expect(await sessionPinningSetting()).toBe(false);
});

test("assigns coding agents from the router cards", async ({ page, request }) => {
  const session = await createSession(request, "coding-agents");
  const bootstrapped = await bootstrapUser(request, session.access_token);
  const organizationId = bootstrapped.organizations[0]!.id;
  await signIn(page, session);
  const router = await createRouterFixture(request, session.access_token, organizationId);
  const routersResponse = await request.get(
    `${apiURL}/v1/organizations/${organizationId}/routers`,
    { headers: authHeaders(session.access_token) },
  );
  const { routers } = (await routersResponse.json()) as {
    routers: Array<Router & { is_default: boolean }>;
  };
  const defaultRouter = routers.find((candidate) => candidate.is_default)!;

  await page.goto("/routers");
  const routerAgents = page.getByRole("list", { name: `${router.name} Coding Agents` });
  const defaultAgents = page.getByRole("list", { name: `${defaultRouter.name} Coding Agents` });
  await expect(defaultAgents.getByRole("listitem").filter({ hasText: "Pi" })).toHaveCount(1);
  await expect(defaultAgents.getByRole("listitem").filter({ hasText: "Codex" })).toHaveCount(0);
  await expect(routerAgents.getByRole("listitem").filter({ hasText: "Codex" })).toHaveCount(0);

  await routerAgents.getByRole("button", { name: `Assign a coding agent to ${router.name}` }).click();
  await page.getByRole("menuitem", { name: "Codex" }).click();
  await expect(routerAgents.getByRole("listitem").filter({ hasText: "Codex" })).toHaveCount(1);
  await expect(defaultAgents.getByRole("listitem").filter({ hasText: "Codex" })).toHaveCount(0);
  const assigned = await request.get(
    `${apiURL}/v1/organizations/${organizationId}/routers/${router.id}`,
    { headers: authHeaders(session.access_token) },
  );
  expect(((await assigned.json()) as { coding_agents: string[] }).coding_agents).toEqual(["codex"]);

  await routerAgents.getByRole("button", { name: "Move Codex to the default router" }).click();
  await expect(defaultAgents.getByRole("listitem").filter({ hasText: "Codex" })).toHaveCount(1);
  await expect(routerAgents.getByRole("listitem").filter({ hasText: "Codex" })).toHaveCount(0);
});

test("OpenAI subscription uses a device code without a localhost callback", async ({ page, request }) => {
  const session = await createSession(request, "codex-device-code");
  await bootstrapUser(request, session.access_token);
  await signIn(page, session);
  await page.route("**/credentials/oauth/sessions", (route) => route.fulfill({
    json: {
      provider: "openai_codex",
      session_token: "test-session",
      authorization_url: "https://auth.openai.com/codex/device",
      user_code: "ABCD-EFGH",
      expires_at: new Date(Date.now() + 900_000).toISOString(),
    },
  }));
  let checks = 0;
  await page.route("**/credentials/oauth/sessions/complete", async (route) => {
    expect(route.request().postDataJSON()).toEqual({ session_token: "test-session", authorization_response: "" });
    checks++;
    await route.fulfill({ status: 400, json: { detail: "OpenAI approval is still pending. Enter the code at OpenAI, finish approval, then try again." } });
  });
  // Keep the test offline; opening OpenAI itself requires real user authorization.
  await page.addInitScript(() => { window.open = (() => ({ location: { href: "" }, close() {} })) as unknown as typeof window.open; });
  await page.goto("/credentials");
  await expect(page.getByRole("region", { name: "Codex Subscriptions" })).toContainText("Not Connected");
  await page.screenshot({ path: "browser-test-results/personal-subscriptions-empty.png" });
  await page.getByRole("button", { name: "Add Codex Subscription", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Add Codex Subscription" });
  await dialog.getByRole("textbox", { name: /Name/ }).fill("Work Plus");
  await page.screenshot({ path: "browser-test-results/add-subscription.png" });
  await expect(dialog).not.toContainText("localhost");
  await dialog.getByRole("button", { name: "Continue To OpenAI" }).click();
  await expect(dialog).toContainText("ABCD-EFGH");
  await expect(dialog.getByRole("textbox")).toHaveCount(0);
  await expect(dialog.getByRole("link", { name: "Continue To OpenAI" })).toHaveAttribute("href", "https://auth.openai.com/codex/device");
  await page.screenshot({ path: "browser-test-results/codex-device-code.png" });
  await dialog.getByRole("button", { name: "Connect Subscription" }).click();
  await expect(dialog.getByRole("alert")).toContainText("still pending");
  await dialog.getByRole("button", { name: "Connect Subscription" }).click();
  await expect.poll(() => checks).toBe(2);
  await dialog.getByRole("button", { name: "Close Subscription Dialog" }).click();
  await expect(dialog).not.toBeVisible();
});

test("manages each personal subscription from its menu", async ({ page, request }) => {
  const session = await createSession(request, "subscription-menu");
  await bootstrapUser(request, session.access_token);
  await signIn(page, session);
  const subscription = {
    id: "cred_codex",
    name: "OPENAI_CODEX_OAUTH_TOKEN",
    label: null,
    provider: "openai",
    auth_scheme: "oauth",
    safe_metadata: { account_email: "plus@example.test" },
    payload_version: 1,
    credential_kind: "oauth",
    credential_scope: "user",
    owner_user_id: "usr_1",
    oauth_provider: "openai_codex",
    created_by_user_id: "usr_1",
    updated_by_user_id: "usr_1",
    created_at: "2026-10-01T00:00:00Z",
    updated_at: "2026-10-01T00:00:00Z",
    last_used_at: "2026-10-19T12:00:00Z",
    unavailable_until: null,
    unavailable_reason: null,
    subscription_active: true,
    deleted_at: null,
  };
  const heldUntil = new Date(Date.now() + 3 * 3600_000).toISOString();
  const held = {
    ...subscription,
    id: "cred_claude_2",
    name: "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN_2",
    safe_metadata: { account_email: "max@example.test" },
    oauth_provider: "anthropic_claude_code",
    provider: "anthropic",
    created_at: "2026-10-02T00:00:00Z",
    unavailable_until: heldUntil,
    unavailable_reason: "Claude Code five hour usage limit reached.",
    subscription_active: false,
    // The API shows a held plan's window full.
    usage: {
      utilization: 1,
      resets_at: heldUntil,
      windows: [{ label: "5 Hour", minutes: 300, utilization: 1, resets_at: heldUntil }],
    },
  };
  const claude = {
    ...held,
    id: "cred_claude",
    name: "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN",
    label: "Personal Max",
    safe_metadata: {},
    created_at: "2026-10-01T00:00:00Z",
    unavailable_until: null,
    unavailable_reason: null,
    subscription_active: true,
    usage: null,
  };
  let listed = [subscription, held, claude];
  await page.route(/\/v1\/organizations\/[^/]+\/credentials(\?[^/]*)?$/, (route) =>
    route.request().method() === "GET"
      ? route.fulfill({
        json: { credentials: listed, personal_subscriptions_allowed: true, aws_assume_role: null },
      })
      : route.fallback(),
  );
  await page.route("**/credentials/OPENAI_CODEX_OAUTH_TOKEN/label", async (route) => {
    expect(route.request().postDataJSON()).toEqual({ label: "Work Plus" });
    listed = [{ ...subscription, label: "Work Plus" }, held, claude];
    await route.fulfill({ json: listed[0] });
  });

  await page.goto("/credentials");
  const claudeGroup = page.getByRole("region", { name: "Claude Code Subscriptions" });
  await expect(claudeGroup).toContainText("Personal Max");
  await expect(claudeGroup.getByRole("meter", { name: "5 Hour Usage" })).toHaveAttribute("aria-valuenow", "100");
  await page.screenshot({ path: "browser-test-results/personal-subscriptions.png" });

  // Each plan band adds a subscription for that plan.
  await claudeGroup.getByRole("button", { name: "Add Claude Code Subscription" }).click();
  const addDialog = page.getByRole("dialog", { name: "Add Claude Code Subscription" });
  await addDialog.getByRole("button", { name: "Close Subscription Dialog" }).click();
  await expect(addDialog).not.toBeVisible();

  await page.getByRole("button", { name: "Manage max@example.test" }).click();
  await expect(page.getByRole("menuitem", { name: "Mark Available" })).toBeVisible();
  await page.keyboard.press("Escape");

  await page.getByRole("button", { name: "Manage plus@example.test" }).click();
  await page.screenshot({ path: "browser-test-results/personal-subscription-menu.png" });
  await page.getByRole("menuitem", { name: "Rename" }).click();
  const rename = page.getByRole("dialog", { name: "Rename Subscription" });
  await rename.getByRole("textbox", { name: "Subscription Name" }).fill("Work Plus");
  await rename.getByRole("button", { name: "Save" }).click();
  await expect(rename).not.toBeVisible();
  await expect(page.getByRole("region", { name: "Codex Subscriptions" })).toContainText("Work Plus");
  await expect(page.getByRole("region", { name: "Codex Subscriptions" })).toContainText("plus@example.test");

  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: "browser-test-results/personal-subscriptions-mobile.png", fullPage: true });
});

test("creates a personal endpoint with a quota share per plan and a monthly limit per key", async ({ page, request }) => {
  const session = await createSession(request, "personal-endpoint");
  await bootstrapUser(request, session.access_token);
  await signIn(page, session);
  const plans = [
    {
      id: "cred_codex",
      kind: "openai_codex",
      title: "ChatGPT",
      plan: "ChatGPT Plus/Pro",
      label: "plus@example.test",
      account_email: "plus@example.test",
      serves: "any_app",
    },
    {
      id: "cred_claude",
      kind: "anthropic_claude_code",
      title: "Claude",
      plan: "Claude Pro/Max",
      label: "max@example.test",
      account_email: "max@example.test",
      serves: "claude_code_only",
    },
    {
      id: "cred_openai",
      kind: "api_key",
      title: "OpenAI",
      provider: "openai",
      plan: "OpenAI API Key",
      label: "Key ending 4f2a",
      account_email: null,
      serves: "any_app",
    },
  ];
  const grant = {
    id: "lgr_cursor",
    client_id: "lnk_personal",
    app_name: "Cursor",
    endpoint: true,
    credential_ids: ["cred_codex", "cred_openai"],
    created_at: "2026-11-20T00:00:00Z",
    budget: [],
    limits: [{ credential_id: "cred_codex", max_percent: 70 }, { credential_id: "cred_openai", monthly_usd: 50 }],
    spend: [
      { credential_id: "cred_codex", spent_usd: 12.4, requests: 31, tokens: 1_240_000, monthly_usd: null, max_percent: 70, used_percent: 42, reached: false, resets_at: null },
      { credential_id: "cred_openai", spent_usd: 12.4, requests: 0, tokens: 0, monthly_usd: 50, max_percent: null, used_percent: null, reached: false, resets_at: null },
    ],
  };
  // An app's Link connection is not an endpoint, and is not listed.
  const appGrant = { ...grant, id: "lgr_app", client_id: "lnk_notes", app_name: "Notes", endpoint: false };
  await page.route(/\/v1\/link\/plans$/, (route) => route.fulfill({ json: { plans } }));
  await page.route(/\/v1\/link\/grants$/, (route) => route.fulfill({ json: { grants: [appGrant] } }));
  let created: unknown = null;
  await page.route(/\/v1\/link\/endpoints$/, async (route) => {
    created = route.request().postDataJSON();
    await route.fulfill({ status: 201, json: { grant, key: "dlk_key_personal" } });
  });

  await page.goto("/credentials?tab=endpoints");
  await expect(page.getByRole("heading", { name: "No Endpoints Yet" })).toBeVisible();
  await page.screenshot({ path: "browser-test-results/personal-endpoints-empty.png" });

  await page.getByRole("button", { name: "Create Endpoint" }).click();
  const dialog = page.getByRole("dialog", { name: "Create Endpoint" });
  // A plan limited to one client says so.
  await expect(dialog).toContainText("Claude Pro/Max · Claude Code Only");
  await dialog.getByRole("textbox").first().fill("Cursor");
  await dialog.getByRole("checkbox", { name: /plus@example\.test/ }).check();
  await dialog.getByRole("textbox", { name: "plus@example.test Most Of Plan" }).fill("70");
  await dialog.getByRole("checkbox", { name: /Key ending 4f2a/ }).check();
  await dialog.getByRole("textbox", { name: /Key ending 4f2a Monthly Limit/ }).fill("50");
  const submit = dialog.getByRole("button", { name: "Create Endpoint" });
  await expect(submit).toBeDisabled();
  await dialog.getByRole("checkbox", { name: /Only for me/ }).check();
  await page.screenshot({ path: "browser-test-results/personal-endpoint-dialog.png" });
  await submit.click();

  await expect(dialog).not.toBeVisible();
  expect(created).toEqual({
    name: "Cursor",
    credential_ids: ["cred_codex", "cred_openai"],
    limits: [{ credential_id: "cred_codex", max_percent: 70 }, { credential_id: "cred_openai", monthly_usd: 50 }],
  });
  const card = page.getByRole("region", { name: "Cursor" });
  await expect(card).toContainText("42% Used · Stops At 70%");
  await expect(card).toContainText("$12.40 of $50.00");
  await expect(card).toContainText("31 Requests · 1.2M Tokens · $12.40 At API Prices This Month");
  await expect(card).toContainText("No Requests This Month");
  await expect(card).toContainText("dlk_key_personal");
  await expect(card).toContainText("/v1");
  await expect(page.getByRole("region", { name: "Notes" })).toHaveCount(0);
  await page.screenshot({ path: "browser-test-results/personal-endpoints.png" });

  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: "browser-test-results/personal-endpoints-mobile.png", fullPage: true });
});

test("saves and selects Bedrock credentials", async ({ page, request }) => {
  const session = await createSession(request, "bedrock-credentials");
  await bootstrapUser(request, session.access_token);
  await signIn(page, session);

  await page.goto("/credentials");
  await page.getByRole("button", { name: "Add Credential" }).click();

  const credentialDialog = page.getByRole("dialog", {
    name: "Add Provider Credential",
  });
  await credentialDialog.getByRole("button", { name: "Provider" }).click();
  await page.getByRole("menuitemradio", { name: "Amazon Bedrock" }).click();
  await credentialDialog
    .getByLabel("Credential Name")
    .fill("Bedrock Smoke IAM");
  await credentialDialog
    .getByRole("group", { name: "Authentication Type" })
    .getByRole("button", { name: "AWS IAM" })
    .click();
  await credentialDialog
    .getByRole("button", { name: "Save Credential" })
    .click();
  await expect(credentialDialog.getByRole("alert")).toHaveText(
    "Enter the AWS region used for Bedrock requests.",
  );
  await credentialDialog.getByLabel("Access Key ID").fill("AKIATESTONLY");
  await credentialDialog.getByLabel("Secret Access Key").fill("test-secret");
  await credentialDialog.getByLabel("AWS Region").fill("us-east-1");
  await credentialDialog
    .getByRole("button", { name: "Save Credential" })
    .click();
  await expect(
    page.getByRole("cell", { name: "Bedrock Smoke IAM", exact: true }),
  ).toBeVisible();

  await page.getByRole("button", { name: "Edit Bedrock Smoke IAM" }).click();
  const editDialog = page.getByRole("dialog", { name: "Edit Credential" });
  await editDialog.getByLabel("AWS Region").fill("us-west-2");
  await editDialog.getByRole("button", { name: "Save Changes" }).click();
  await expect(editDialog).toHaveCount(0);
  await expect(page.getByText("us-west-2", { exact: true })).toBeVisible();

  await page.goto("/routers/new");
  await page.getByRole("button", { name: "Add Models" }).first().click();
  await page.getByRole("searchbox", { name: "Search Models" }).fill("Claude Sonnet 5.5");
  await page.getByRole("checkbox", { name: "Select Claude Sonnet 5.5" }).check();
  await page.getByRole("button", { name: "Add Selected Models" }).click();

  // A plan-only model asks for no saved key until it lists Key.
  await expect(
    page.getByRole("button", { name: "Claude Sonnet 5.5 Saved Credential" }),
  ).toHaveCount(0);
  await page.getByRole("button", { name: "Add Key to Claude Sonnet 5.5" }).click();
  await page
    .getByRole("button", { name: "Claude Sonnet 5.5 Saved Credential" })
    .click();
  await page
    .getByRole("menuitemradio", {
      name: "Bedrock Smoke IAM · Amazon Bedrock",
    })
    .click();
  await expect(
    page.getByRole("button", { name: "Claude Sonnet 5.5 Saved Credential" }),
  ).toHaveText(/Bedrock Smoke IAM/);
});

test("saves subscription credential sources and API fallback", async ({ page, request }) => {
  const session = await createSession(request, "subscription-router");
  const bootstrapped = await bootstrapUser(request, session.access_token);
  const organizationId = bootstrapped.organizations[0]!.id;
  // Managed Anthropic keys exist only where the API has ANTHROPIC_API_KEY, so
  // the fallback credential is a saved key rather than the managed one.
  const credentialResponse = await request.post(
    `${apiURL}/v1/organizations/${organizationId}/credentials/provider-credentials`,
    {
      headers: authHeaders(session.access_token),
      data: {
        label: "Browser Anthropic Key",
        provider: "anthropic",
        auth: { type: "api_key", api_key: "sk-ant-browser-test-only" },
      },
    },
  );
  expect(credentialResponse.status()).toBe(201);
  const credentialId = ((await credentialResponse.json()) as { id: string }).id;
  await signIn(page, session);

  await page.goto("/routers/new");
  await page.getByRole("button", { name: "Add Models" }).first().click();
  await page.getByRole("searchbox", { name: "Search Models" }).fill("Claude Sonnet 5.5");
  await page.getByRole("checkbox", { name: "Select Claude Sonnet 5.5" }).check();
  await page.getByRole("button", { name: "Add Selected Models" }).click();

  // The model starts on Plan; its saved Key after it is the fallback.
  const sources = page.getByRole("group", { name: "Claude Sonnet 5.5 Sources" });
  await expect(
    sources.getByRole("button", { name: "Remove Plan from Claude Sonnet 5.5" }),
  ).toBeVisible();
  await sources.getByRole("button", { name: "Add Key to Claude Sonnet 5.5" }).click();
  const savedKey = page.getByRole("button", { name: "Claude Sonnet 5.5 Saved Credential" });
  await savedKey.click();
  await page.getByRole("menuitemradio", { name: /Browser Anthropic Key/ }).click();
  await expect(savedKey).toHaveText(/Browser Anthropic Key/);

  await page.getByRole("button", { name: "Next" }).click();
  await expect(page.getByText("Step 2 of 3: Routing")).toBeVisible();
  await page.getByRole("button", { name: "Next" }).click();
  await expect(page.getByText("Step 3 of 3: Finish")).toBeVisible();
  await page.getByLabel("Router Name").fill("Browser Subscription Router");
  await page.getByRole("button", { name: "Create" }).click();
  await expect(page).toHaveURL(/\/routers\/rtr_[^/]+$/);
  const routerId = new URL(page.url()).pathname.split("/").pop()!;

  const response = await request.get(
    `${apiURL}/v1/organizations/${organizationId}/routers/${routerId}`,
    { headers: authHeaders(session.access_token) },
  );
  expect(response.status()).toBe(200);
  const router = (await response.json()) as {
    model_sources: Record<string, string[]>;
    provider_credential_ids: Record<string, string>;
  };
  expect(router.model_sources["anthropic/claude-sonnet-5-5"]).toEqual(["plan", "key"]);
  expect(router.provider_credential_ids.anthropic).toBe(credentialId);

  await page.reload();
  await page.getByRole("button", { name: "Models & Keys", exact: true }).click();
  const reloadedSources = page.getByRole("group", { name: "Claude Sonnet 5.5 Sources" });
  await expect(reloadedSources).toHaveText(/^1\s*Plan.*2\s*Key/);
  await expect(
    page.getByRole("button", { name: "Claude Sonnet 5.5 Saved Credential" }),
  ).toHaveText(/Browser Anthropic Key/);
});

test("saves and selects Microsoft Azure credentials", async ({ page, request }) => {
  const session = await createSession(request, "azure-credentials");
  await bootstrapUser(request, session.access_token);
  await signIn(page, session);

  await page.goto("/credentials");
  await page.getByRole("button", { name: "Add Credential" }).click();

  const credentialDialog = page.getByRole("dialog", {
    name: "Add Provider Credential",
  });
  await credentialDialog.getByRole("button", { name: "Provider" }).click();
  await page.getByRole("menuitemradio", { name: "Microsoft Azure" }).click();
  await credentialDialog.getByLabel("Credential Name").fill("Azure Smoke");
  await credentialDialog.getByLabel("API Key").fill("azure-test-key");
  await credentialDialog
    .getByRole("button", { name: "Save Credential" })
    .click();
  await expect(credentialDialog.getByRole("alert")).toHaveText(
    "Enter the Azure resource endpoint.",
  );
  await credentialDialog
    .getByLabel("Endpoint", { exact: true })
    .fill("https://dari-smoke.services.ai.azure.com/");
  await credentialDialog
    .getByRole("button", { name: "Save Credential" })
    .click();
  await expect(
    page.getByRole("cell", { name: "Azure Smoke", exact: true }),
  ).toBeVisible();

  await page.getByRole("button", { name: "Edit Azure Smoke" }).click();
  const editDialog = page.getByRole("dialog", { name: "Edit Credential" });
  await expect(editDialog.getByLabel("Endpoint", { exact: true })).toHaveValue(
    "https://dari-smoke.services.ai.azure.com",
  );
  await editDialog
    .getByLabel("Endpoint", { exact: true })
    .fill("https://dari-smoke-eu.openai.azure.com");
  await editDialog.getByRole("button", { name: "Save Changes" }).click();
  await expect(editDialog).toHaveCount(0);
  await page.getByRole("button", { name: "Edit Azure Smoke" }).click();
  await expect(editDialog.getByLabel("Endpoint", { exact: true })).toHaveValue(
    "https://dari-smoke-eu.openai.azure.com",
  );
  await editDialog.getByRole("button", { name: "Close Credential Dialog" }).click();

  await page.goto("/routers/new");
  await page.getByRole("button", { name: "Add Models" }).first().click();
  await page
    .getByRole("searchbox", { name: "Search Models" })
    .fill("Claude Sonnet 5.5");
  await page
    .getByRole("checkbox", { name: "Select Claude Sonnet 5.5" })
    .check();
  await page.getByRole("button", { name: "Add Selected Models" }).click();

  await page.getByRole("button", { name: "Add Key to Claude Sonnet 5.5" }).click();
  await page
    .getByRole("button", { name: "Claude Sonnet 5.5 Saved Credential" })
    .click();
  await page
    .getByRole("menuitemradio", { name: "Azure Smoke · Microsoft Azure" })
    .click();
  await expect(
    page.getByRole("button", { name: "Claude Sonnet 5.5 Saved Credential" }),
  ).toHaveText(/Azure Smoke/);
});

test("filters evals by model and thinking level", async ({ page, request }) => {
  const session = await createSession(request, "eval-filter");
  const user = await bootstrapUser(request, session.access_token);
  const organizationId = user.organizations[0].id;
  const opus = "anthropic/claude-opus-5-5";
  for (const [name, scores] of Object.entries({
    "Opus Medium Eval": [
      { model_id: opus, score: 70, thinking_level: "medium" },
      { model_id: "openai/gpt-6.2-sol", score: 60, thinking_level: "high" },
    ],
    "Opus Max Eval": [{ model_id: opus, score: 80, thinking_level: "max" }],
    "Sol Only Eval": [{ model_id: "openai/gpt-6.2-sol", score: 65 }],
  })) {
    const response = await request.post(
      `${apiURL}/v1/organizations/${organizationId}/evals`,
      { headers: authHeaders(session.access_token), data: { name, scores } },
    );
    expect(response.status()).toBe(201);
  }
  await signIn(page, session);

  await page.goto("/evals");
  await page.getByRole("button", { name: "Filter Evals by Model" }).click();
  const dialog = page.getByRole("dialog", { name: "Filter Evals by Model" });
  await expect(dialog.getByRole("group", { name: "Anthropic" })).toBeVisible();
  await dialog.getByRole("searchbox", { name: "Search Models" }).fill("opus");
  await dialog.getByRole("searchbox", { name: "Search Models" }).press("Enter");
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("group", { name: "OpenAI" })).toHaveCount(0);
  await dialog.getByRole("checkbox", { name: /^claude-opus-5-5 \d/ }).check();
  await expect(dialog.getByText("Matches 2 of")).toBeVisible();
  const levels = dialog.getByRole("group", {
    name: `Thinking Levels for ${opus}`,
  });
  await levels.getByRole("button", { name: "Medium" }).click();
  await expect(levels.getByRole("button", { name: "Medium" })).toHaveAttribute("aria-pressed", "true");
  await expect(levels.getByRole("button", { name: "Any Level" })).toHaveAttribute("aria-pressed", "false");
  await expect(dialog.getByText("Matches 1 of")).toBeVisible();
  await page.screenshot({ path: "browser-test-results/eval-model-filter.png" });
  await dialog.getByRole("button", { name: "Apply" }).click();

  await expect(page).toHaveURL(/model=anthropic%2Fclaude-opus-5-5%3Amedium/);
  await expect(page.getByRole("link", { name: "Open Opus Medium Eval" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Open Opus Max Eval" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Open Sol Only Eval" })).toHaveCount(0);
  await page.screenshot({ path: "browser-test-results/eval-model-filter-applied.png" });

  await page.getByRole("button", { name: "Clear Filter" }).click();
  await expect(page.getByRole("link", { name: "Open Sol Only Eval" })).toBeVisible();
});

test("charts eval scores against cost per task", async ({ page, request }) => {
  const session = await createSession(request, "eval-results");
  const user = await bootstrapUser(request, session.access_token);
  const organizationId = user.organizations[0].id;
  const response = await request.post(
    `${apiURL}/v1/organizations/${organizationId}/evals`,
    {
      headers: authHeaders(session.access_token),
      data: {
        name: "Repo Tasks Eval",
        description: "Coding tasks rebuilt from merged pull requests.",
        scores: [
          {
            model_id: "anthropic/claude-opus-5-5",
            score: 82,
            thinking_level: "high",
            metadata_json: { cost_per_task_usd: 1.4 },
          },
          {
            model_id: "openai/gpt-6.2-sol",
            score: 74,
            thinking_level: "high",
            metadata_json: { cost_per_task_usd: 0.31 },
          },
          {
            model_id: "anthropic/claude-sonnet-5-5",
            score: 70,
            thinking_level: "high",
            metadata_json: { cost_per_task_usd: 0.9 },
          },
          { model_id: "openai/gpt-6-luna", score: 79, thinking_level: "high" },
        ],
      },
    },
  );
  expect(response.status()).toBe(201);
  await signIn(page, session);

  await page.goto("/evals");
  const card = page.getByRole("link", { name: "Open Repo Tasks Eval" });
  await expect(card).toContainText("Cheapest");
  await expect(card).toContainText("Best Score");
  await page.screenshot({ path: "browser-test-results/eval-cards.png" });

  await card.click();
  await expect(page.getByRole("heading", { name: "Score vs Cost per Task" })).toBeVisible();
  await expect(page.getByText("1 of 4 scores have no published cost")).toBeVisible();
  const table = page.getByRole("table");
  await expect(table.getByRole("row")).toHaveCount(5);
  await table.getByRole("button", { name: "Sort by Cost / Task, ascending" }).click();
  await expect(table.getByRole("row").nth(1)).toContainText("$0.31");
  await page.screenshot({
    path: "browser-test-results/eval-results-chart.png",
    fullPage: true,
  });
});

test("filters conversations and opens conversation detail", async ({
  page,
  request,
}) => {
  const session = await createSession(request, "activity");
  const user = await bootstrapUser(request, session.access_token);
  const organizationId = user.organizations[0]?.id;
  if (!organizationId) throw new Error("Bootstrapped user has no organization.");
  const router = await createRouterFixture(
    request,
    session.access_token,
    organizationId,
  );
  const targetStartedAt = Date.now();
  let focusedContinuationId: string | null = null;
  for (let step = 0; step < 31; step += 1) {
    const ingestedId = await ingestConversation(
      organizationId,
      router.id,
      "browser-smoke-target",
      {
        model:
          step === 0 ? "openai/gpt-5.6-sol" : "openai/gpt-5.6-terra",
        step,
        receivedAt: new Date(targetStartedAt + step).toISOString(),
        requestKind: step === 0 ? "user_message" : "tool_continuation",
      },
    );
    if (step === 15) focusedContinuationId = ingestedId;
  }
  if (!focusedContinuationId) {
    throw new Error("Focused continuation fixture was not created.");
  }
  await ingestConversation(
    organizationId,
    router.id,
    "browser-smoke-distractor",
  );
  // The extra router keeps this org above the onboarding threshold.
  await signIn(page, session, { expectOnboarding: false });

  await page.goto("/activity/conversations");
  const target = page.getByRole("button", {
    name: "Open Agent Session browser-smoke-target",
  });
  const distractor = page.getByRole("button", {
    name: "Open Agent Session browser-smoke-distractor",
  });
  await expect(target).toBeVisible();
  await expect(distractor).toBeVisible();

  await page
    .getByRole("searchbox", { name: "Search conversations" })
    .fill("browser-smoke-target");
  await expect(target).toBeVisible();
  await expect(distractor).toHaveCount(0);

  await target.click();
  await expect(page).toHaveURL(/\/activity\/conversations\//);
  await expect(
    page.getByRole("heading", {
      name: "Agent Session browser-smoke-target",
    }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Conversation Timeline" }),
  ).toBeVisible();
  await expect(
    page.getByText(
      "Showing 2 of 2 Timeline Rows · 31 of 31 Model Steps Loaded",
      { exact: false },
    ),
  ).toBeVisible();
  await expect(
    page.getByText("2 Models Used · 2 Route Segments · 31 Model Steps"),
  ).toBeVisible();
  const continuationGroup = page.getByRole("button", {
    name: /Agent Steps/,
  });
  await expect(continuationGroup).toBeVisible();
  await expect(
    page.getByText("Agent Steps · 1 Model Used", { exact: true }),
  ).toBeVisible();
  await expect(page.getByText("Agent Step", { exact: true })).toHaveCount(0);
  const collapsedGroupCenter = await verticalCenter(continuationGroup);
  await continuationGroup.click();
  expect(
    Math.abs((await verticalCenter(continuationGroup)) - collapsedGroupCenter),
  ).toBeLessThan(2);
  await expect(
    page.getByText("Agent Steps · 1 Model Used", { exact: true }),
  ).toBeVisible();
  await expect(page.getByText("Agent Step", { exact: true })).toHaveCount(30);
  await continuationGroup.click();
  expect(
    Math.abs((await verticalCenter(continuationGroup)) - collapsedGroupCenter),
  ).toBeLessThan(2);
  await expect(page.getByText("User Message", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Show Route" }).click();
  const modelRoute = page.getByRole("list", { name: "Model Route" });
  await expect(modelRoute).toBeVisible();
  await expect(modelRoute.getByRole("listitem")).toHaveCount(2);
  await expect(modelRoute.getByRole("listitem").nth(0)).toContainText(
    "openai/gpt-5.6-sol",
  );
  await expect(modelRoute.getByRole("listitem").nth(1)).toContainText(
    "openai/gpt-5.6-terra",
  );

  const focusedURL = new URL(page.url());
  focusedURL.searchParams.set("step", focusedContinuationId);
  await page.evaluate((url) => {
    window.history.pushState({}, "", url);
    window.dispatchEvent(new PopStateEvent("popstate"));
  }, focusedURL.toString());
  const focusedContinuation = page.locator(
    `button[aria-controls="conversation-step-${focusedContinuationId}"]`,
  );
  await expect(focusedContinuation).toHaveAttribute("aria-expanded", "true");
  await expect(focusedContinuation).toBeInViewport({ ratio: 1 });
  await focusedContinuation.click();
  await expect(focusedContinuation).toHaveAttribute("aria-expanded", "false");
  const focusedGroup = page.getByRole("button", { name: /Agent Steps/ });
  await focusedGroup.click();
  await focusedGroup.scrollIntoViewIfNeeded();
  const refocusedCollapsedGroupCenter = await verticalCenter(focusedGroup);
  await focusedGroup.click();
  await expect
    .poll(async () =>
      Math.abs(
        (await verticalCenter(focusedGroup)) - refocusedCollapsedGroupCenter,
      ),
    )
    .toBeLessThan(2);
  await expect(focusedContinuation).toHaveAttribute("aria-expanded", "false");
});

test("the activity chart's series are models or thinking levels, never both", async ({ page, request }) => {
  const session = await createSession(request, "activity-series");
  const user = await bootstrapUser(request, session.access_token);
  const organizationId = user.organizations[0]?.id;
  if (!organizationId) throw new Error("Bootstrapped user has no organization.");
  const router = await createRouterFixture(request, session.access_token, organizationId);
  await ingestConversation(organizationId, router.id, "browser-series-session");
  await signIn(page, session, { expectOnboarding: false });

  await page.goto("/activity");
  await expect(page.getByRole("heading", { name: "Model Mix" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Hide openai/gpt-5.6-sol" })).toBeVisible();
  await page.getByRole("button", { name: "Thinking Level", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Thinking Level Mix" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Hide No Thinking Level" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Hide openai/gpt-5.6-sol" })).toHaveCount(0);

  // Another tab over the same filters shows its own data, not what this one remembered.
  await page.getByRole("link", { name: "Models & Routing" }).click();
  await expect(page.getByRole("heading", { name: "Provider & Model Allocation" })).toBeVisible();
});

test("returning to an Activity tab shows what it last loaded while it refreshes", async ({
  page,
  request,
}) => {
  const session = await createSession(request, "activity-tabs");
  const user = await bootstrapUser(request, session.access_token);
  const organizationId = user.organizations[0]?.id;
  if (!organizationId) throw new Error("Bootstrapped user has no organization.");
  const router = await createRouterFixture(request, session.access_token, organizationId);
  await ingestConversation(organizationId, router.id, "browser-tabs-session");
  await signIn(page, session, { expectOnboarding: false });

  await page.goto("/activity/conversations");
  const listed = page.getByRole("button", { name: "Open Agent Session browser-tabs-session" });
  await expect(listed).toBeVisible();
  await page.getByRole("link", { name: "Models & Routing" }).click();
  await expect(listed).toHaveCount(0);

  // Hold the list's refresh: the remembered page shows anyway.
  let releaseList = () => {};
  const listHeld = new Promise<void>((resolve) => {
    releaseList = resolve;
  });
  await page.route(/\/routing\/activity\/conversations\?/, async (route) => {
    await listHeld;
    await route.continue();
  });
  await page.getByRole("link", { name: "Agent Sessions" }).click();
  await expect(listed).toBeVisible();
  releaseList();
});

test("jumps between correlated tool calls and results", async ({
  page,
  request,
}) => {
  const session = await createSession(request, "tool-exchange-navigation");
  const user = await bootstrapUser(request, session.access_token);
  const organizationId = user.organizations[0]?.id;
  if (!organizationId) throw new Error("Bootstrapped user has no organization.");
  const router = await createRouterFixture(
    request,
    session.access_token,
    organizationId,
  );
  const conversationId = "browser-smoke-tool-exchange";
  const toolCallId = "call_browser_smoke_read";
  const exchangeContextHash = "a".repeat(64);
  const toolCall = {
    id: toolCallId,
    type: "function",
    function: {
      name: "Read File",
      arguments: JSON.stringify({ path: "AGENTS.md" }),
    },
  };
  const startedAt = Date.now();

  const callRequestId = await ingestConversation(
    organizationId,
    router.id,
    conversationId,
    {
      requestId: `chatcmpl-${conversationId}-call`,
      receivedAt: new Date(startedAt).toISOString(),
      hasTools: true,
      clientResponse: {
        choices: [
          {
            message: {
              role: "assistant",
              content: null,
              tool_calls: [toolCall],
            },
          },
        ],
      },
      toolSkillEvents: [
        {
          event_type: "tool_call",
          tool_call_id: toolCallId,
          exchange_context_hash: exchangeContextHash,
          capability_id: "read_file",
          observed_name: "Read File",
          evidence_source: "model_tool_call",
          ordinal: 0,
        },
      ],
    },
  );
  const resultRequestId = await ingestConversation(
    organizationId,
    router.id,
    conversationId,
    {
      requestId: `chatcmpl-${conversationId}-result`,
      requestKind: "tool_continuation",
      receivedAt: new Date(startedAt + 1_000).toISOString(),
      hasTools: true,
      clientRequest: {
        model: router.id,
        messages: [
          { role: "user", content: "Read the repository instructions." },
          {
            role: "assistant",
            content: null,
            tool_calls: [toolCall],
          },
          {
            role: "tool",
            tool_call_id: toolCallId,
            content: "# AGENTS.md\nRepository instructions loaded.",
          },
        ],
      },
      toolResultObservations: [
        {
          tool_call_id: toolCallId,
          exchange_context_hash: exchangeContextHash,
          ordinal: 0,
        },
      ],
    },
  );
  await signIn(page, session, { expectOnboarding: false });

  await page.goto("/activity/conversations");
  await page
    .getByRole("button", {
      name: `Open Agent Session ${conversationId}`,
    })
    .click();
  const conversationURL = new URL(page.url());
  conversationURL.searchParams.set("step", callRequestId);
  await page.goto(conversationURL.toString());
  await page.getByText("Tool Calls", { exact: true }).click();
  const resultLink = page.getByRole("link", {
    name: "Open Result For Read File",
  });
  await expect(resultLink).toBeVisible();

  await resultLink.click();
  await expect(page).toHaveURL(
    new RegExp(`step=${resultRequestId}.*tool_call=${toolCallId}`),
  );
  const callLink = page.getByRole("link", {
    name: "Open Call For Read File",
  });
  await expect(callLink).toBeVisible();
  expect(
    await verticalCenter(page.getByText("Tool Results", { exact: true })),
  ).toBeLessThan(
    await verticalCenter(page.getByText("Model Response", { exact: true })),
  );

  await callLink.click();
  await expect(page).toHaveURL(
    new RegExp(`step=${callRequestId}.*tool_call=${toolCallId}`),
  );
  await expect(resultLink).toBeVisible();
});

test("agent sessions separate main, individual agents and background query lists", async ({ page, request }) => {
  const session = await createSession(request, "session-tabs");
  const user = await bootstrapUser(request, session.access_token);
  const organizationId = user.organizations[0]!.id;
  const router = await createRouterFixture(request, session.access_token, organizationId);
  let mainRef = "";
  let agentRef = "";
  const contexts = [
    { requestClass: "main" },
    { requestClass: "subagent", agentId: "agent-a", parentAgentId: "root", agentType: "Explore" },
    { requestClass: "subagent", agentId: "agent-b", parentAgentId: "root" },
    { requestClass: "workflow", agentId: "workflow-a" },
    { requestClass: "auxiliary" },
    { requestClass: "compaction" },
    { requestClass: "side_reply" },
  ];
  for (const [step, agentContext] of contexts.entries()) {
    const ref = await ingestConversation(organizationId, router.id, `tabs-loop-${step}`, {
      step, agentSessionId: "hconv_browser_tabs", agentContext,
      clientRequest: { messages: [{ role: "user", content: `${agentContext.requestClass} ${agentContext.agentId ?? "query"}` }] },
    });
    if (step === 0) mainRef = ref;
    if (step === 2) agentRef = ref;
  }
  await signIn(page, session, { expectOnboarding: false });
  await page.goto(`/activity/conversations/${mainRef}?step=${agentRef}`);
  await expect(page.getByLabel("Subagent", { exact: true })).toHaveValue("agent-b");
  await expect(page.getByRole("button", { name: /^Subagents 2$/ })).toHaveAttribute("aria-pressed", "true");
  const detailRequests: string[] = [];
  page.on("request", (req) => {
    if (req.url().includes(`/routing/activity/conversations/${mainRef}?`)) detailRequests.push(req.url());
  });
  await page.evaluate(() => {
    const url = new URL(window.location.href);
    url.searchParams.set("tool_call", "same-stream-tool");
    window.history.pushState({}, "", url);
    window.dispatchEvent(new PopStateEvent("popstate"));
  });
  await expect(page).toHaveURL(/tool_call=same-stream-tool/);
  await expect(page.getByLabel("Subagent", { exact: true })).toHaveValue("agent-b");
  await page.waitForTimeout(200);
  expect(detailRequests).toHaveLength(0);
  await page.evaluate(() => {
    const url = new URL(window.location.href);
    url.searchParams.set("step", "missing-step");
    window.history.pushState({}, "", url);
    window.dispatchEvent(new PopStateEvent("popstate"));
  });
  await expect(page.getByText("Agent Session Could Not Be Loaded", { exact: true })).toBeVisible();
  await page.evaluate(() => {
    const url = new URL(window.location.href);
    url.searchParams.delete("step");
    url.searchParams.delete("tool_call");
    window.history.pushState({}, "", url);
    window.dispatchEvent(new PopStateEvent("popstate"));
  });
  await expect(page.getByLabel("Subagent", { exact: true })).toHaveValue("agent-b");
  await expect(page.getByText("Agent Session Could Not Be Loaded", { exact: true })).toHaveCount(0);
  await page.goto(`/activity/conversations/${mainRef}`);
  await expect(page.getByRole("button", { name: /^Main 1$/ })).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("button", { name: /^Subagents 2$/ }).click();
  await expect(page.getByLabel("Subagent", { exact: true })).toHaveValue("agent-a");
  await page.getByLabel("Subagent", { exact: true }).selectOption("agent-b");
  await expect(page.getByRole("heading", { name: "Conversation Timeline" })).toBeVisible();
  await page.getByRole("button", { name: /^Workflows 1$/ }).click();
  await expect(page.getByLabel("Workflow Agent")).toHaveValue("workflow-a");
  for (const label of ["Auxiliary", "Compaction", "Side Replies"]) {
    await page.getByRole("button", { name: new RegExp(`^${label} 1$`) }).click();
    await expect(page.getByRole("heading", { name: "Queries", exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Context Runs" })).toHaveCount(0);
    await expect(page.getByText("1 of 1 Queries Loaded")).toBeVisible();
  }
  // A tab opened before shows again without loading, and the session's
  // header stays up while a tab loads.
  detailRequests.length = 0;
  await page.getByRole("button", { name: /^Main 1$/ }).click();
  await expect(page.getByRole("heading", { name: "Conversation Timeline" })).toBeVisible();
  await page.getByRole("button", { name: /^Auxiliary 1$/ }).click();
  await expect(page.getByText("1 of 1 Queries Loaded")).toBeVisible();
  expect(detailRequests).toHaveLength(0);
  await expect(page.getByLabel("Loading Conversation")).toHaveCount(0);
});

test("links agent sessions to the pull request they worked on", async ({ page, request }) => {
  const session = await createSession(request, "pull-requests");
  const user = await bootstrapUser(request, session.access_token);
  const organizationId = user.organizations[0]!.id;
  const router = await createRouterFixture(request, session.access_token, organizationId);
  const repository = "acme/web";
  const main = { requestClass: "main" };
  // One session pushes its branch and opens the pull request; a later one pushes the same branch.
  const openerRef = await ingestConversation(organizationId, router.id, "pr-opener", {
    agentSessionId: "hconv_browser_pr_opener",
    agentContext: main,
    gitEvents: [
      { kind: "push", repository, branch: "fix-login", ordinal: 0 },
      { kind: "opened", repository, number: 482, title: "Fix login", branch: "fix-login", ordinal: 1 },
    ],
  });
  await ingestConversation(organizationId, router.id, "pr-follower", {
    agentSessionId: "hconv_browser_pr_follower",
    agentContext: main,
    gitEvents: [{ kind: "push", repository, branch: "fix-login", ordinal: 0 }],
  });
  await ingestConversation(organizationId, router.id, "no-pr", {
    agentSessionId: "hconv_browser_no_pr",
    agentContext: main,
  });
  await signIn(page, session, { expectOnboarding: false });

  await page.goto("/activity/conversations");
  await expect(page.getByRole("button", { name: "Open Agent Session hconv_browser_no_pr" })).toBeVisible();
  const pills = page.getByRole("link", { name: "web#482", exact: true });
  await expect(pills).toHaveCount(2);
  await expect(pills.first()).toHaveAttribute("href", "https://github.com/acme/web/pull/482");
  await expect(pills.first()).toHaveAttribute("target", "_blank");

  await page.goto(`/activity/conversations/${openerRef}`);
  await expect(page.getByRole("link", { name: "web#482", exact: true })).toBeVisible();
  await page.getByRole("link", { name: "Open web#482 In Activity" }).click();
  await expect(page).toHaveURL(/\/activity\/pull-requests\/acme\/web\/482$/);
  await expect(page.getByRole("heading", { name: /#482.*Fix login/ })).toBeVisible();
  await expect(page.getByRole("button", { name: /^Open Agent Session hconv_browser_pr_/ })).toHaveCount(2);
  await expect(page.getByRole("button", { name: "Open Agent Session hconv_browser_no_pr" })).toHaveCount(0);

  await page.goto("/activity/pull-requests");
  await expect(page.getByRole("link", { name: "web#482", exact: true })).toHaveAttribute("href", "https://github.com/acme/web/pull/482");
  await page.getByRole("row", { name: /web#482/ }).getByText("Shared / Unassigned").click();
  await expect(page).toHaveURL(/\/activity\/pull-requests\/acme\/web\/482$/);
});

test("Dari Link: a developer creates a project in the console", async ({ page, request }) => {
  const consoleURL = requiredEnv("BROWSER_TEST_CONSOLE_URL");
  const session = await createSession(request, "dari-link");
  await bootstrapUser(request, session.access_token);
  const storageKey = `sb-${new URL(supabaseURL).hostname.split(".")[0]}-auth-token`;
  await page.addInitScript(
    ({ key, value }) => window.localStorage.setItem(key, JSON.stringify(value)),
    { key: storageKey, value: session },
  );

  // An organization with no projects opens on a new one: no CLI, no key.
  await page.goto(consoleURL);
  await expect(page).toHaveURL(/\/new$/);
  await page.getByPlaceholder("My App").fill("Bench");
  await page.getByLabel("Redirect URI 1").fill("https://bench.example/dari/callback");
  await expect(page.getByRole("radio", { name: /^Server/ })).toHaveAttribute("aria-checked", "true");
  await page.getByRole("button", { name: "Create Project" }).click();

  // The environment, client secret included, is shown this once.
  await expect(page.getByRole("heading", { name: "Bench Is Ready" })).toBeVisible();
  const env = page.locator("pre");
  await expect(env).toContainText(/DARI_CLIENT_ID=lnk_/);
  await expect(env).toContainText(/DARI_CLIENT_SECRET=dlk_cs_/);
  await page.getByRole("button", { name: "Continue To Project" }).click();

  // A project nobody connected to yet shows how to connect, and no users.
  await expect(page.getByRole("heading", { name: "Bench", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Project" })).toContainText("Bench");
  await expect(page.locator("pre").first()).not.toContainText("dlk_cs_");
  await page.getByRole("link", { name: "Users" }).click();
  await expect(page.getByText("No Users Yet")).toBeVisible();
  await page.screenshot({ path: "browser-test-results/dari-link-console.png", fullPage: true });

  // Billing is the organization's, shown in the project: nobody connected,
  // no card yet.
  await page.getByRole("link", { name: "Billing" }).click();
  await expect(page).toHaveURL(/\/projects\/lnk_[^/]+\/billing$/);
  await expect(page.getByRole("heading", { name: "Billing" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "This Month" })).toBeVisible();
  await expect(page.getByText("0 of 100 free users")).toBeVisible();
  await expect(page.getByText("$0.25 per user a month")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Users By Month" })).toBeVisible();
  await expect(page.getByText("No Card On File")).toBeVisible();
  await expect(page.getByRole("link", { name: "Users" })).toBeVisible();
  await page.screenshot({ path: "browser-test-results/dari-link-billing.png", fullPage: true });
});

async function createSession(
  request: APIRequestContext,
  scenario: string,
): Promise<BrowserSession> {
  const suffix = `${scenario}-${Date.now()}-${Math.random().toString(16).slice(2)}`;
  const response = await request.get(`${authURL}/test/session`, {
    params: {
      subject: `browser-${suffix}`,
      email: `${suffix}@example.test`,
      display_name: "Browser Test User",
    },
  });
  expect(response.ok()).toBeTruthy();
  return (await response.json()) as BrowserSession;
}

async function bootstrapUser(
  request: APIRequestContext,
  accessToken: string,
): Promise<BootstrappedUser> {
  const response = await request.post(`${apiURL}/v1/me/bootstrap`, {
    headers: authHeaders(accessToken),
  });
  expect(response.status()).toBe(200);
  return (await response.json()) as BootstrappedUser;
}

async function signIn(
  page: Page,
  session: BrowserSession,
  { expectOnboarding = true }: { expectOnboarding?: boolean } = {},
): Promise<void> {
  const storageKey = `sb-${new URL(supabaseURL).hostname.split(".")[0]}-auth-token`;
  await page.addInitScript(
    ({ key, value }) => window.localStorage.setItem(key, JSON.stringify(value)),
    { key: storageKey, value: session },
  );
  await page.goto("/routers");
  await expect(page).toHaveURL(/\/routers$/);
  if (expectOnboarding) {
    // An org with at most one router opens the setup guide once its routers
    // load; dismiss it so flows start from the routers page instead of
    // racing the dialog.
    await page.getByRole("button", { name: "Close Setup Guide" }).click();
  }
  await expect(page.getByRole("heading", { name: "Routers", exact: true })).toBeVisible();
}

async function createRouterFixture(
  request: APIRequestContext,
  accessToken: string,
  organizationId: string,
): Promise<Router> {
  const response = await request.post(
    `${apiURL}/v1/organizations/${organizationId}/routers`,
    {
      headers: authHeaders(accessToken),
      data: {
        name: "Browser Activity Router",
        enabled_models: ["openai/gpt-5.6-sol", "openai/gpt-5.6-terra"],
        model_sources: {
          "openai/gpt-5.6-sol": ["managed"],
          "openai/gpt-5.6-terra": ["managed"],
        },
      },
    },
  );
  expect(response.status()).toBe(201);
  return (await response.json()) as Router;
}

async function ingestConversation(
  organizationId: string,
  routerId: string,
  conversationId: string,
  {
    model = "openai/gpt-5.6-sol",
    agentSessionId,
    agentContext,
    step = 0,
    receivedAt = new Date().toISOString(),
    requestId = `chatcmpl-${conversationId}-${step}`,
    requestKind = "user_message",
    hasTools = false,
    clientRequest = {
      model: routerId,
      messages: [{ role: "user", content: `hello from ${conversationId}` }],
    },
    clientResponse = {
      choices: [
        { message: { role: "assistant", content: "browser smoke response" } },
      ],
    },
    toolSkillEvents = [],
    toolResultObservations = [],
    gitEvents = [],
  }: {
    model?: string;
    agentSessionId?: string;
    agentContext?: { requestClass: string; agentId?: string; parentAgentId?: string; agentType?: string };
    step?: number;
    receivedAt?: string;
    requestId?: string;
    requestKind?: "user_message" | "tool_continuation";
    hasTools?: boolean;
    clientRequest?: Record<string, unknown>;
    clientResponse?: Record<string, unknown>;
    toolSkillEvents?: ToolSkillEvent[];
    toolResultObservations?: ToolResultObservation[];
    gitEvents?: Array<Record<string, unknown>>;
  } = {},
): Promise<string> {
  const usage = {
    input_tokens: 24,
    cache_read_tokens: 0,
    cache_write_tokens: 0,
    output_tokens: 12,
    total_tokens: 36,
    input_cost_usd: "0.00003",
    cache_read_cost_usd: "0",
    cache_write_cost_usd: "0",
    output_cost_usd: "0.00012",
    total_cost_usd: "0.00015",
    pricing_known: true,
  };
  return recordRequest({
    request_id: requestId,
    organization_id: organizationId,
    router_id: routerId,
    api_key_id: null,
    attributed_user_id: null,
    received_at: receivedAt,
    completed_at: receivedAt,
    stream: false,
    zdr: false,
    status: "completed",
    source_protocol: "openai_chat",
    request_kind: requestKind,
    conversation_id: conversationId,
    agent_session_id: agentSessionId,
    request_metadata: agentContext ? {
      schema_version: 1,
      agent_context: agentContext,
      item_counts: { total: 1, message: 1, reasoning: 0, tool_call: 0, tool_result: 0, hosted_tool_call: 0, hosted_tool_result: 0 },
      message_role_counts: { system: 0, developer: 0, user: 1, assistant: 0 },
      tool_call_counts: { function: 0, custom: 0, hosted: 0 },
      declared_tool_counts: { total: 0, function: 0, custom: 0, hosted: 0 },
      item_content_modality_counts: { text: 1, image: 0 },
      continuation_state_counts: { total: 0, openai_reasoning: 0, anthropic_thinking: 0, anthropic_redacted_thinking: 0 },
      instructions_present: false, reasoning_history_present: false, prompt_cache_key_present: false, user_present: false, controls: {},
    } : undefined,
    prefix_match_depth: null,
    prefix_warm_tokens: null,
    message_count: 1,
    has_tools: hasTools,
    selected_model: model,
    selected_provider: "openai",
    provider_key_source: "managed",
    selector_latency_ms: 10,
    provider_latency_ms: 20,
    total_latency_ms: 30,
    client_request_json: JSON.stringify(clientRequest),
    client_request_format: "chat_projection_v1",
    client_response_json: JSON.stringify(clientResponse),
    selector: {
      selector_model: "openai/gpt-5.6-luna",
      candidate_models: [model],
      evals: [],
      cost_estimates: [],
      previous_model: null,
      reason: "browser smoke fixture",
      prompt_json: null,
      output_text: null,
      usage,
    },
    provider_call: { stop_reason: "stop", usage },
    tool_skill_events: toolSkillEvents,
    tool_result_observations: toolResultObservations,
    git_events: gitEvents,
    prefix_entry: null,
  });
}

// The routing service's own request ingest, run inside its container, stores
// the report as a served request would: its row, tool and git rows, and
// content blobs in the store Activity reads.
const RECORD_REQUEST = `
import { sharedRoutingDb } from "./src/db/client";
import { routingIngestFromDb } from "./src/platform/hosted_ingest";
const id = await routingIngestFromDb(sharedRoutingDb).recordRequest(JSON.parse(await Bun.stdin.text()));
console.log(id);
process.exit(0);
`;

function recordRequest(report: Record<string, unknown>): string {
  return execFileSync("docker", ["compose", "exec", "-T", "routing", "bun", "-e", RECORD_REQUEST], {
    input: JSON.stringify(report),
    encoding: "utf8",
  }).trim().split("\n").at(-1)!;
}

async function verticalCenter(locator: Locator): Promise<number> {
  const bounds = await locator.boundingBox();
  if (!bounds) throw new Error("Expected the tool correlation link to be visible.");
  return bounds.y + bounds.height / 2;
}

function authHeaders(accessToken: string): Record<string, string> {
  return { Authorization: `Bearer ${accessToken}` };
}

function requiredEnv(name: string): string {
  const value = process.env[name]?.trim();
  if (!value) throw new Error(`${name} is required.`);
  return value;
}
