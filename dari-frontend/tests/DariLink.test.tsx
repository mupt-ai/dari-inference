import { expect, mock, test } from "bun:test";
import React, {
  type ButtonHTMLAttributes,
  type InputHTMLAttributes,
} from "react";
import { renderToStaticMarkup } from "react-dom/server";

// Bun does not resolve the "@/" alias, so every aliased module is registered.
mock.module("@/components/EvalFormSections", () => ({
  HelpTooltip: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));
mock.module("@/components/ui/button", () => ({
  Button: ({
    variant: _variant,
    size: _size,
    ...props
  }: ButtonHTMLAttributes<HTMLButtonElement> & {
    variant?: string;
    size?: string;
  }) => <button {...props} />,
}));
mock.module("@/components/ui/input", () => ({
  Input: (props: InputHTMLAttributes<HTMLInputElement>) => <input {...props} />,
}));
mock.module("@/components/ui/checkbox", () => ({
  Checkbox: (props: InputHTMLAttributes<HTMLInputElement>) => (
    <input type="checkbox" readOnly {...props} />
  ),
}));
mock.module("@/components/ui/card", () => ({
  Card: ({ children }: { children: React.ReactNode }) => <section>{children}</section>,
  CardContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  CardHeader: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  CardTitle: ({ children }: { children: React.ReactNode }) => <h2>{children}</h2>,
}));
mock.module("@/components/ui/confirm-dialog", () => ({
  ConfirmDialog: () => null,
}));
mock.module("@/components/ui/dialog-classes", () => ({
  DIALOG_CONTENT_CLASS: "",
  DIALOG_OVERLAY_CLASS: "",
}));
mock.module("@/lib/api", () => ({ apiFetch: async () => undefined }));
// Bun shares module mocks across test files: stub every export the
// credentials tests import too, so file order does not matter.
mock.module("@/lib/auth", () => ({
  startSubscriptionOAuth: async () => undefined,
  completeSubscriptionOAuth: async () => undefined,
  renameSubscription: async () => undefined,
  createProviderCredential: async () => undefined,
  deleteProviderCredential: async () => undefined,
  markCredentialAvailable: async () => undefined,
  setSubscriptionAutoReset: async () => undefined,
  updateProviderCredential: async () => undefined,
}));
const utils = await import("../src/lib/utils");
mock.module("@/lib/utils", () => utils);
const link = await import("../src/lib/link");
mock.module("@/lib/link", () => link);
// Render menu items inline so the static markup shows each card's actions.
const dropdown = await import("../src/components/ui/dropdown-menu");
mock.module("@/components/ui/dropdown-menu", () => ({
  ...dropdown,
  DropdownMenu: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  DropdownMenuTrigger: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  DropdownMenuContent: ({ children }: { children: React.ReactNode }) => <menu>{children}</menu>,
  DropdownMenuItem: ({ children }: { children: React.ReactNode }) => <li>{children}</li>,
}));
const logo = await import("../src/components/LinkLogo");
mock.module("@/components/LinkLogo", () => logo);
const connectDialog = await import("../src/components/SubscriptionConnectDialog");
mock.module("@/components/SubscriptionConnectDialog", () => connectDialog);

const {
  formatTokenCount,
  linkBudgetFields,
  linkBudgetFromFields,
  linkInitialChoice,
  linkPlanNotes,
  linkReturn,
  linkStartsAtShare,
  parseLinkAuthorizeRequest,
  postLinkStep,
} = link;
const {
  LinkDoneStep,
  LinkIntroStep,
  LinkKeyStep,
  LinkRemoveStep,
  LinkSelectStep,
  LinkShareStep,
  LinkSubscriptionStep,
  LinkSubscriptionView,
} = await import("../src/components/LinkPopup");
const { ConnectedAppCards, connectedAppLimits } =
  await import("../src/components/ConnectedApps");
const { LinkAppsTable, parseRedirectUris } =
  await import("../src/components/LinkApps");

type LinkConsentPlan = import("../src/lib/link").LinkConsentPlan;
type LinkConsent = import("../src/lib/link").LinkConsent;

const QUERY = {
  response_type: "code",
  client_id: "lnk_1",
  redirect_uri: "https://notes.example/dari/callback",
  code_challenge: "c".repeat(43),
  code_challenge_method: "S256",
  state: "s1",
};

function request(extra: Record<string, string> = {}) {
  return parseLinkAuthorizeRequest(new URLSearchParams({ ...QUERY, ...extra }))!;
}

const CODEX: LinkConsentPlan = {
  id: "cred_codex",
  kind: "openai_codex",
  title: "ChatGPT",
  provider: "openai_codex",
  name: "OPENAI_CODEX_OAUTH_TOKEN",
  label: null,
  account_email: "me@example.test",
  unavailable_until: null,
  usage: [
    { minutes: 300, utilization: 0.42, resets_at: "2099-01-01T00:00:00Z" },
    { minutes: 10080, utilization: 0.1, resets_at: "2099-01-01T00:00:00Z" },
  ],
  serves: "any_app",
  usable: true,
};
const CLAUDE: LinkConsentPlan = {
  ...CODEX,
  id: "cred_claude",
  kind: "anthropic_claude_code",
  title: "Claude",
  provider: "anthropic_claude_code",
  label: "Work Max",
  usage: [],
  serves: "claude_code",
  usable: false,
};
const OPENROUTER: LinkConsentPlan = {
  ...CODEX,
  id: "cred_openrouter",
  kind: "api_key",
  title: "OpenRouter",
  provider: "openrouter",
  name: "LINK_OPENROUTER",
  label: "Key ending 4f2a",
  account_email: null,
  usage: [],
};

function consent(extra: Partial<LinkConsent> = {}): LinkConsent {
  return {
    app: { client_id: "lnk_1", name: "Notes", redirect_host: "notes.example" },
    plans: [],
    connectable: ["anthropic_claude_code", "openai_codex"],
    key_providers: [
      { id: "anthropic", name: "Anthropic" },
      { id: "openrouter", name: "OpenRouter" },
    ],
    grant: null,
    ...extra,
  };
}

test("reads the authorization request the gateway sent, and nothing else", () => {
  expect(
    request({
      response_mode: "web_message",
      client: "claude_code codex",
      plans: "openai_codex,anthropic_claude_code,api_key",
      key_providers: "openrouter anthropic",
      purpose_any_app: " Runs your chat ",
    }),
  ).toEqual({
    clientId: "lnk_1",
    redirectUri: "https://notes.example/dari/callback",
    state: "s1",
    codeChallenge: "c".repeat(43),
    webMessage: true,
    clients: ["claude_code", "codex"],
    plans: ["openai_codex", "anthropic_claude_code", "api_key"],
    keyProviders: ["openrouter", "anthropic"],
    purposes: { any_app: "Runs your chat" },
    grantId: null,
  });
  expect(request({ grant_id: "lgr_1" }).grantId).toBe("lgr_1");
  for (const broken of [
    { response_type: "token" },
    { code_challenge_method: "plain" },
    { code_challenge: "short" },
    { redirect_uri: "not a url" },
    { client_id: "" },
  ]) {
    expect(
      parseLinkAuthorizeRequest(new URLSearchParams({ ...QUERY, ...broken })),
    ).toBeNull();
  }
});

test("returns the result to the popup's opener, or on the redirect URI", () => {
  const popup = request({ response_mode: "web_message" });
  // Only the app's own origin can read the message.
  expect(linkReturn(popup, { code: "dlk_code_1" }, true)).toEqual({
    kind: "message",
    message: { type: "dari-link", code: "dlk_code_1", state: "s1" },
    targetOrigin: "https://notes.example",
  });
  // A popup that lost its opener, or a full-page flow, redirects.
  for (const back of [
    linkReturn(popup, { code: "dlk_code_1" }, false),
    linkReturn(request(), { code: "dlk_code_1" }, true),
  ]) {
    expect(back).toEqual({
      kind: "redirect",
      url: "https://notes.example/dari/callback?code=dlk_code_1&state=s1",
    });
  }
  expect(linkReturn(request(), { error: "access_denied" }, false)).toEqual({
    kind: "redirect",
    url: "https://notes.example/dari/callback?error=access_denied&state=s1",
  });
});

test("turns token limits into a budget and back", () => {
  expect(linkBudgetFromFields({ 300: "100K", 10080: "" })).toEqual([
    { window_minutes: 300, max_tokens: 100_000 },
  ]);
  expect(linkBudgetFromFields({ 300: "2500", 10080: "1.5m" })).toEqual([
    { window_minutes: 300, max_tokens: 2500 },
    { window_minutes: 10080, max_tokens: 1_500_000 },
  ]);
  for (const bad of ["0", "-5", "half", "5x"]) {
    expect(linkBudgetFromFields({ 300: bad })).toBeNull();
  }
  // The editor shows the exact cap, so saving unchanged keeps it.
  expect(linkBudgetFields([{ window_minutes: 10080, max_tokens: 1_250_000 }])).toEqual({
    10080: "1,250,000",
  });
  expect(linkBudgetFromFields(linkBudgetFields([{ window_minutes: 300, max_tokens: 100_500 }]))).toEqual([
    { window_minutes: 300, max_tokens: 100_500 },
  ]);
  expect([999, 1200, 312_000, 2_000_000].map(formatTokenCount)).toEqual([
    "999",
    "1.2K",
    "312K",
    "2M",
  ]);
  expect(connectedAppLimits([])).toEqual([]);
  expect(
    connectedAppLimits([
      { window_minutes: 10080, max_tokens: 500_000, used_tokens: 312_000, resets_at: null },
      { window_minutes: 300, max_tokens: 100_000, used_tokens: 120_000, resets_at: "2026-11-16T00:00:00Z" },
    ]),
  ).toEqual([
    { minutes: 300, name: "Per 5 Hours", summary: "120K of 100K in 5 hours", percent: 100, atCap: true },
    { minutes: 10080, name: "Per Week", summary: "312K of 500K this week", percent: 62, atCap: false },
  ]);
});

test("a new connection ticks every usable plan; an update starts from its grant", () => {
  const fresh = linkInitialChoice(consent({ plans: [CLAUDE, CODEX, OPENROUTER] }));
  expect([...fresh.selected]).toEqual(["cred_codex", "cred_openrouter"]);
  // History stays off unless the user turns it on.
  expect(fresh.saveHistory).toBe(false);
  const update = linkInitialChoice(
    consent({
      plans: [CODEX, OPENROUTER],
      grant: { id: "lgr_1", credential_ids: ["cred_openrouter"], budget: [], save_history: true },
    }),
  );
  expect([...update.selected]).toEqual(["cred_openrouter"]);
  expect(update.saveHistory).toBe(true);
});

test("someone with a usable plan, or updating, starts at sharing", () => {
  expect(linkStartsAtShare(consent())).toBe(false);
  // A plan the app cannot use is no reason to skip the intro.
  expect(linkStartsAtShare(consent({ plans: [CLAUDE] }))).toBe(false);
  expect(linkStartsAtShare(consent({ plans: [CODEX] }))).toBe(true);
  expect(
    linkStartsAtShare(
      consent({ grant: { id: "lgr_1", credential_ids: [], budget: [], save_history: false } }),
    ),
  ).toBe(true);
});

test("each plan row says its account, its usage, and what the app may do with it", () => {
  expect(linkPlanNotes(CODEX, "Notes", { any_app: "Runs your chat." })).toEqual([
    "me@example.test",
    "42% of its quota used",
    "Notes says: Runs your chat",
  ]);
  expect(linkPlanNotes(CLAUDE, "Notes", {})).toEqual([
    "Work Max",
    "Only Claude Code can use it, so Notes cannot",
  ]);
  expect(
    linkPlanNotes({ ...CODEX, unavailable_until: "2099-01-01T00:00:00Z" }, "Notes", {}),
  ).toEqual(["me@example.test", "At its usage limit"]);
  expect(linkPlanNotes(OPENROUTER, "Notes", {})).toEqual(["API key", "Key ending 4f2a"]);
});

const noop = () => undefined;

const FLOW = {
  provider: "openai_codex" as const,
  session_token: "session",
  authorization_url: "https://provider.example/authorize",
  user_code: "ABCD-1234",
  expires_at: "2099-01-01T00:00:00Z",
};

function subscriptionView(props: {
  kind: "openai_codex" | "anthropic_claude_code";
  flow: typeof FLOW | (Omit<typeof FLOW, "user_code"> & { user_code: null });
  polling: boolean;
  error?: string;
}) {
  return renderToStaticMarkup(
    <LinkSubscriptionView
      response=""
      completing={false}
      error={props.error ?? null}
      onResponseChange={noop}
      onRetry={noop}
      onContinue={noop}
      onBack={noop}
      onClose={noop}
      kind={props.kind}
      flow={props.flow}
      polling={props.polling}
    />,
  );
}

// The checkbox with this label, whatever order its attributes render in.
function checkbox(markup: string, label: string): string {
  const escaped = label.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return markup.match(new RegExp(`<input[^>]*aria-label="${escaped}"[^>]*>`))?.[0] ?? "";
}

test("the intro says what connecting means and where the user returns", () => {
  const markup = renderToStaticMarkup(
    <LinkIntroStep consent={consent()} onContinue={noop} onClose={noop} />,
  );
  expect(markup).toContain("Notes Uses Dari To Connect Your AI Subscriptions");
  expect(markup).toContain("Returns to notes.example");
  expect(markup).toContain("Use what you already pay for: Claude, ChatGPT or an API key.");
  expect(markup).toContain("It sees your Dari email and each shared plan&#x27;s account email, never a key");
  expect(markup).toMatch(/<button[^>]*>Continue<\/button>/);
  expect(markup).toContain('aria-label="Close"');
  expect(markup).not.toContain('aria-label="Back"');
  // An app that asks only for keys says so.
  expect(
    renderToStaticMarkup(
      <LinkIntroStep consent={consent({ connectable: [] })} onContinue={noop} onClose={noop} />,
    ),
  ).toContain("Notes Uses Dari To Connect Your AI API Keys");
  const nothing = renderToStaticMarkup(
    <LinkIntroStep
      consent={consent({ connectable: [], key_providers: [] })}
      onContinue={noop}
      onClose={noop}
    />,
  );
  expect(nothing).toContain("Nothing To Connect");
  expect(nothing).not.toContain(">Continue<");
});

test("choosing what to connect shows a tile per plan kind and per key provider", () => {
  const markup = renderToStaticMarkup(
    <LinkSelectStep
      consent={consent()}
      onSubscription={noop}
      onKey={noop}
      onBack={noop}
      onClose={noop}
    />,
  );
  expect(markup).toContain("Choose What To Connect");
  expect(markup).toContain("Subscriptions");
  expect(markup).toContain("Pro, Max or Ultra plan");
  expect(markup).toContain("Plus or Pro plan");
  expect(markup).toContain("API Keys");
  expect(markup).toContain(">OpenRouter<");
  // Every tile carries its provider's mark.
  expect(markup.match(/<svg viewBox="0 0 24 24"/g)?.length).toBe(4);
  expect(markup).toContain('aria-label="Back"');
  expect(
    renderToStaticMarkup(
      <LinkSelectStep
        consent={consent({ key_providers: [] })}
        onSubscription={noop}
        onKey={noop}
        onBack={noop}
        onClose={noop}
      />,
    ),
  ).toContain("Select Your Subscription");
});

test("an API key is pasted once, hidden, and a rejection shows in the card", () => {
  const markup = renderToStaticMarkup(
    <LinkKeyStep
      appName="Notes"
      provider={{ id: "openrouter", name: "OpenRouter" }}
      apiKey=""
      submitting={false}
      error="OpenRouter rejected the key."
      onKeyChange={noop}
      onSubmit={noop}
      onBack={noop}
      onClose={noop}
    />,
  );
  expect(markup).toContain("Add Your OpenRouter API Key");
  expect(markup).toMatch(/<input[^>]*type="password"[^>]*class="[^"]*font-mono/);
  expect(markup).toContain("Notes never sees it.");
  expect(markup).toMatch(/role="alert"[^>]*>OpenRouter rejected the key.</);
  // Nothing pasted yet: nothing to add.
  expect(markup).toMatch(/<button[^>]*disabled=""[^>]*>Add Key<\/button>/);
});

test("a subscription signs in inside the card, starting as the step opens", () => {
  expect(
    renderToStaticMarkup(
      <LinkSubscriptionStep
        organizationId="org_1"
        kind="anthropic_claude_code"
        onSaved={noop}
        onBack={noop}
        onClose={noop}
      />,
    ),
  ).toContain("Starting sign-in…");
  const markup = subscriptionView({
    kind: "anthropic_claude_code",
    flow: { ...FLOW, user_code: null },
    polling: false,
  });
  expect(markup).toContain("Sign In To Claude");
  expect(markup).toContain("Sign in at Claude and approve.");
  expect(markup).toMatch(/<a href="https:\/\/provider.example\/authorize" target="_blank"[^>]*>Open Claude/);
  expect(markup).toContain("Paste the code Claude shows you.");
  expect(markup).toMatch(/<button[^>]*disabled=""[^>]*>Continue<\/button>/);
  expect(markup).not.toContain('role="dialog"');
});

test("a device code waits on its own, with Continue only once waiting fails", () => {
  const waiting = subscriptionView({ kind: "openai_codex", flow: FLOW, polling: true });
  expect(waiting).toContain("Enter this code at OpenAI to approve.");
  expect(waiting).toContain("ABCD-1234");
  expect(waiting).toContain("Waiting for your approval. This window continues on its own.");
  // The step's one button opens the provider; nothing to press here.
  expect(waiting).toMatch(/<a href="https:\/\/provider.example\/authorize"[^>]*>Open ChatGPT/);
  expect(waiting).not.toContain(">Continue<");
  const failed = subscriptionView({
    kind: "openai_codex",
    flow: FLOW,
    polling: false,
    error: "The sign-in was declined.",
  });
  expect(failed).not.toContain("Waiting for your approval");
  expect(failed).toMatch(/role="alert"[^>]*>The sign-in was declined.</);
  expect(failed).toMatch(/<button[^>]*type="submit"[^>]*>Continue<\/button>/);
  expect(failed).not.toMatch(/<button[^>]*disabled=""[^>]*>Continue<\/button>/);
});

function shareStep(
  plans: LinkConsentPlan[],
  selected: string[],
  extra: Partial<LinkConsent> = {},
  saveHistory = false,
) {
  return renderToStaticMarkup(
    <LinkShareStep
      request={request({ purpose_any_app: "Runs your chat" })}
      consent={consent({ plans, ...extra })}
      email="me@example.test"
      selected={new Set(selected)}
      saveHistory={saveHistory}
      submitting={false}
      error={null}
      onToggle={noop}
      onSaveHistoryChange={noop}
      onRemove={noop}
      onConnectAnother={noop}
      onSwitchAccount={noop}
      onAllow={noop}
      onDeny={noop}
    />,
  );
}

test("sharing ticks plans, offers to remove each, and keeps history off by default", () => {
  const markup = shareStep([CLAUDE, CODEX, OPENROUTER], ["cred_codex", "cred_openrouter"]);
  expect(markup).toContain("Share With Notes");
  // The usable plans come first, ticked, with what the app says it is for.
  expect(markup.indexOf("Share ChatGPT me@example.test")).toBeLessThan(
    markup.indexOf("Share Claude Work Max"),
  );
  expect(checkbox(markup, "Share ChatGPT me@example.test")).toContain('checked=""');
  expect(markup).toContain("Notes says: Runs your chat");
  expect(markup).toContain("API key · Key ending 4f2a");
  // A Claude plan serves only Claude Code, which this app does not run.
  expect(checkbox(markup, "Share Claude Work Max")).toContain('disabled=""');
  expect(markup).toContain("Only Claude Code can use it, so Notes cannot");
  for (const plan of ["ChatGPT me@example.test", "Claude Work Max", "OpenRouter Key ending 4f2a"]) {
    expect(markup).toContain(`aria-label="Remove ${plan}"`);
  }
  expect(markup).toContain("Connect Another");
  expect(markup).toContain("Save Conversation History");
  expect(checkbox(markup, "Save conversation history")).not.toContain('checked=""');
  expect(markup).toMatch(/<button[^>]*>Allow<\/button>/);
  expect(markup).not.toMatch(/<button[^>]*disabled=""[^>]*>Allow<\/button>/);
  expect(markup).toContain(">Deny<");
  expect(markup).toContain("Returns to notes.example. Signed in as me@example.test.");
  // No key is asked for here.
  expect(markup).not.toContain('type="password"');
});

test("with nothing ticked, sharing cannot be allowed", () => {
  const markup = shareStep([CLAUDE], []);
  expect(markup).toMatch(/<button[^>]*disabled=""[^>]*>Allow<\/button>/);
  // Nothing more to connect: no way to try.
  expect(shareStep([CODEX], [], { connectable: [], key_providers: [] })).not.toContain(
    "Connect Another",
  );
});

test("update mode titles the step for the change and saves it with its history", () => {
  const markup = shareStep(
    [CODEX],
    ["cred_codex"],
    { grant: { id: "lgr_1", credential_ids: ["cred_codex"], budget: [], save_history: true } },
    true,
  );
  expect(markup).toContain("Update Plans For Notes");
  expect(markup).toMatch(/<button[^>]*>Save<\/button>/);
  expect(markup).not.toContain("Share With Notes");
  expect(checkbox(markup, "Save conversation history")).toContain('checked=""');
});

test("removing asks first, then deletes", () => {
  const markup = renderToStaticMarkup(
    <LinkRemoveStep plan={OPENROUTER} removing={false} error={null} onRemove={noop} onBack={noop} onClose={noop} />,
  );
  expect(markup).toContain("Remove OpenRouter API Key");
  expect(markup).toContain("Key ending 4f2a");
  expect(markup).toContain("Dari deletes this key.");
  expect(markup).toMatch(/<button[^>]*>Remove<\/button>/);
  expect(
    renderToStaticMarkup(
      <LinkRemoveStep plan={CODEX} removing={false} error={null} onRemove={noop} onBack={noop} onClose={noop} />,
    ),
  ).toContain("Dari deletes the sign-in it holds for this plan.");
});

test("approving says connected while the code goes back", () => {
  const markup = renderToStaticMarkup(<LinkDoneStep appName="Notes" updated={false} />);
  expect(markup).toContain("Connected");
  expect(markup).toContain("Returning to Notes");
});

test("the popup tells its opener each step, as its own message type", () => {
  const posted: Array<[unknown, string]> = [];
  const opener = { postMessage: (message: unknown, origin: string) => void posted.push([message, origin]) } as unknown as Window;
  postLinkStep(request({ response_mode: "web_message" }), "choose_plans", opener);
  // Not a popup an app opened: nothing to tell.
  postLinkStep(request(), "choose_plans", opener);
  postLinkStep(request({ response_mode: "web_message" }), "connect_subscription", null);
  expect(posted).toEqual([
    [{ type: "dari-link-event", version: "1", event: "choose_plans", state: "s1" }, "https://notes.example"],
  ]);
});

test("connected apps list what each shares, used, and whether it saves history", () => {
  const markup = renderToStaticMarkup(
    <ConnectedAppCards
      apps={[
        {
          id: "lgr_1",
          client_id: "lnk_1",
          app_name: "Notes",
          credential_ids: ["cred_codex"],
          created_at: "2026-11-01T10:00:00Z",
          budget: [
            { window_minutes: 10080, max_tokens: 500_000, used_tokens: 312_000, resets_at: null },
          ],
          save_history: true,
          plans: [
            {
              id: "cred_codex",
              kind: "openai_codex",
              title: "ChatGPT",
              provider: "openai_codex",
              label: null,
              account_email: "me@example.test",
            },
          ],
          usage: {
            requests: 1234,
            errors: 0,
            input_tokens: 1000,
            output_tokens: 500,
            cache_read_tokens: 0,
            cache_write_tokens: 0,
          },
        },
      ]}
      highlighted="lgr_1"
      onEditLimit={() => undefined}
      onSaveHistoryChange={() => undefined}
      onDisconnect={() => undefined}
    />,
  );
  // A "Manage On Dari" link marks the app it named.
  expect(markup).toMatch(/<article[^>]*aria-current="true"/);
  expect(markup).toContain("Notes");
  expect(markup).toContain("ChatGPT · me@example.test");
  expect(markup.replace(/<!-- -->/g, "")).toContain("1.2K requests · 1.5K tokens");
  expect(markup).toContain("Per Week");
  expect(markup).toContain("312K of 500K this week");
  expect(markup).toContain("Edit Usage Limit");
  expect(markup).toContain("Disconnect");
  expect(checkbox(markup, "Save conversation history for Notes")).toContain('checked=""');
  expect(
    renderToStaticMarkup(
      <ConnectedAppCards
        apps={[]}
        onEditLimit={() => undefined}
        onSaveHistoryChange={() => undefined}
        onDisconnect={() => undefined}
      />,
    ),
  ).toContain("No Apps Connected");
});

test("registered apps show their client id and redirect URIs", () => {
  expect(
    parseRedirectUris(" https://a.example/cb\nhttp://localhost:3000/cb\nhttps://a.example/cb "),
  ).toEqual(["https://a.example/cb", "http://localhost:3000/cb"]);
  const markup = renderToStaticMarkup(
    <LinkAppsTable
      apps={[
        {
          client_id: "lnk_1",
          name: "Notes",
          redirect_uris: ["https://a.example/cb"],
          confidential: true,
          created_at: "2026-11-01T10:00:00Z",
          disabled_at: null,
          client_secret: null,
        },
        {
          client_id: "lnk_2",
          name: "Old",
          redirect_uris: ["https://b.example/cb"],
          confidential: false,
          created_at: "2026-10-01T10:00:00Z",
          disabled_at: "2026-11-02T10:00:00Z",
          client_secret: null,
        },
      ]}
    />,
  );
  // An enabled server app can rotate its secret or be disabled; a disabled one says so.
  expect(markup).toContain("Rotate Secret");
  expect(markup.match(/>Disable</g)).toHaveLength(1);
  expect(markup).toContain(">Disabled<");
  expect(markup).toContain("lnk_1");
  expect(markup).toContain("Server");
  expect(markup).toContain("https://a.example/cb");
  expect(renderToStaticMarkup(<LinkAppsTable apps={[]} />)).toContain(
    "No apps yet",
  );
});
