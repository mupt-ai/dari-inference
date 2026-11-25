import { createHash } from "node:crypto";
import type { SQL } from "bun";
import { isRecord } from "@mupt-ai/dari-router/policy-engine";
import { HttpError } from "@mupt-ai/dari-gateway/http/errors";
import type { LinkAppRecord } from "@mupt-ai/dari-gateway/link/grants";
import { linkKeyProviderName } from "@mupt-ai/dari-gateway/link/key_providers";
import type { LinkUsers } from "@mupt-ai/dari-gateway/link/service";
import type { LinkSignIn, LinkSubscription, LinkUsageWindow } from "@mupt-ai/dari-gateway/platform/platform";
import { checkProviderKey } from "@mupt-ai/dari-gateway/providers/key_check";
import {
  SUBSCRIPTION_PROVIDERS,
  SubscriptionOAuthInputError,
  SubscriptionOAuthProviderError,
  completeOAuth,
  startOAuth,
  type OAuthFetch,
  type OAuthTokens,
  type SubscriptionProvider,
} from "@mupt-ai/dari-gateway/self_host/subscriptions/oauth";

import { authenticateApiKey } from "../auth/api_keys";
import { InvalidSupabaseToken, type SupabaseJwtVerifier } from "../auth/supabase_jwt";
import type { CredentialCipher } from "../credentials/cipher";
import type { RoutingDb } from "../db/client";
import { newId } from "../db/ids";

/** What a user's Link pages and management keys need from the control plane's rows. */
export type LinkUserStore = Pick<
  LinkUsers,
  | "registerApp" | "manager" | "plans" | "plansOnComputers" | "plansWithIds" | "addKey" | "startConnect" | "completeConnect"
  | "removePlan"
> & { redeemSignIn: LinkSignIn["redeem"] };

export type LinkUserDeps = {
  db: () => RoutingDb;
  /** The control plane's credential cipher; `keyName` is the key it seals with. */
  cipher: () => CredentialCipher & { keyName: string };
  verifyJwt: () => SupabaseJwtVerifier;
  fetch: OAuthFetch;
};

// Each subscription's credential name; a second connection of a kind is `_2`, and so on.
const SUBSCRIPTION_CREDENTIAL_NAMES: Record<SubscriptionProvider, string> = {
  openai_codex: "OPENAI_CODEX_OAUTH_TOKEN",
  anthropic_claude_code: "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN",
  meta_muse: "META_MUSE_OAUTH_TOKEN",
  opencode_go: "OPENCODE_GO_OAUTH_TOKEN",
  github_copilot: "GITHUB_COPILOT_OAUTH_TOKEN",
  xai_grok: "XAI_GROK_OAUTH_TOKEN",
  vercel_token_pass: "VERCEL_TOKEN_PASS_API_KEY",
};

// Platform admins act as an admin of any organization (`ADMIN_EMAILS`).
const PLATFORM_ADMIN_EMAILS = new Set(["avyay@mupt.ai", "ben@mupt.ai"]);
const PROVIDER_PATTERN = /^[a-z][a-z0-9_.-]{0,119}$/;
const LINK_FLOW_KEYS = ["expires_at", "flow_payload", "link", "provider", "version"];
const SIGN_IN_KEYS = ["issued_at", "sign_in", "state", "user_id", "version"];
const INVALID_SESSION = "Invalid subscription authorization session.";

/**
 * Link's users on hosted Dari: who a Dari key
 * or app session is, a user's plans and API keys, and the subscriptions and
 * keys they add. Rules stay the gateway's; this stores, reads, and checks.
 * Provider calls and encryption happen before a pooled connection is taken.
 */
export function linkUserStore(deps: LinkUserDeps): LinkUserStore {
  const run = <T>(use: (sql: SQL) => Promise<T>) => deps.db().run(use);

  // A sealed object of version 1, as the control plane's `_seal` writes it; null for anything else.
  const unseal = async (token: string): Promise<Record<string, unknown> | null> => {
    try {
      const cipher = deps.cipher();
      const decoded: unknown = JSON.parse(await cipher.decrypt(token, cipher.keyName));
      return isRecord(decoded) && decoded.version === 1 ? decoded : null;
    } catch {
      return null;
    }
  };

  return {
    // An app belongs to the organization of the key that registers it; without one, to none (RFC 7591).
    async registerApp(app: LinkAppRecord, apiKey: string | undefined) {
      await run(async (sql) => {
        const owner = apiKey === undefined ? null : await developerKey(sql, apiKey);
        await insertApp(sql, app, owner);
      });
    },

    // The user of a personal management key, or of a signed-in Dari app session (a JWT).
    async manager(apiKey) {
      if (apiKey.split(".").length === 3) {
        let subject: string;
        try {
          subject = await deps.verifyJwt()(apiKey);
        } catch (error) {
          if (error instanceof InvalidSupabaseToken) throw unauthenticated();
          throw error;
        }
        const userId = await run((sql) => userIdForSupabaseSubject(sql, subject));
        if (userId === null) throw unauthenticated();
        return userId;
      }
      return await run(async (sql) => {
        const auth = await authenticateApiKey(sql, apiKey, { requiredKeyType: "management" });
        if (auth === null) throw unauthenticated();
        // Grants use one person's subscriptions, so only a key that is theirs acts.
        if (auth.credentialUserId === null) {
          throw new HttpError(403, "Use your personal Dari key, such as the one `dari login` saves.", "permission_denied");
        }
        return auth.credentialUserId;
      });
    },

    plans: (subject) => run((sql) => userPlans(sql, subject)),

    // The plans the user's connected gateways report (local_subscriptions).
    plansOnComputers: (subject) => run(async (sql) => (await sql`
      SELECT provider, gateway_name FROM local_subscriptions
      WHERE owner_user_id = ${subject} AND updated_at > now() - interval '1 day'
      ORDER BY connected_at, id
    `).map((row: { provider: SubscriptionProvider; gateway_name: string }) => ({ provider: row.provider, computer: row.gateway_name }))),

    async plansWithIds(ids) {
      if (ids.length === 0) return [];
      return await run((sql) => plansWithIds(sql, ids));
    },

    // Forget one of the user's plans or keys; their grants are untouched.
    removePlan: (subject, credentialId) => run((sql) => removeUserPlan(sql, subject, credentialId)),

    // One of the user's provider API keys, stored once its provider does not refuse it.
    async addKey(subject, rawProvider, apiKey) {
      const userId = requireSubject(subject);
      const provider = rawProvider.trim().toLowerCase();
      if (!PROVIDER_PATTERN.test(provider)) {
        throw invalidRequest(
          "Routing provider must start with a lowercase letter and contain only lowercase letters, numbers, '.', '_', or '-'.",
        );
      }
      const value = apiKey.trim();
      if (!value) throw invalidRequest("The API key must be non-empty.");
      // Only a definite refusal blocks the key; a provider outage lets it through.
      if ((await checkProviderKey({ provider, key: value, fetch: deps.fetch as typeof fetch })).result === "rejected") {
        throw invalidRequest(`${provider} rejected this API key. Check the key and try again.`);
      }
      const { ciphertext, keyName } = await deps.cipher().encrypt(value);
      const credentialId = newId("cred");
      await run((sql) => insertApiKey(sql, { credentialId, userId, provider, value, ciphertext, keyName }));
      return { subject: userId, credentialId };
    },

    // A subscription's provider sign-in, bound to no user yet: its state travels sealed.
    async startConnect(kind) {
      let authorization;
      try {
        authorization = await startOAuth(kind, { fetch: deps.fetch });
      } catch (error) {
        if (error instanceof SubscriptionOAuthProviderError) throw new HttpError(502, error.message, "provider_error");
        throw error;
      }
      const flow = `{${Object.keys(authorization.flow).sort()
        .map((key) => `${pythonString(key)}:${pythonString(authorization.flow[key]!)}`).join(",")}}`;
      const { ciphertext } = await deps.cipher().encrypt(
        `{"expires_at":${pythonFloat(authorization.expiresAt.getTime() / 1000)},"flow_payload":${flow},`
          + `"link":true,"provider":${pythonString(kind)},"version":1}`,
      );
      return { session: ciphertext, authorizationUrl: authorization.authorizationUrl, userCode: authorization.userCode };
    },

    // The subscription a sign-in returned, stored as the user's; null while the provider waits on them.
    async completeConnect(subject, session, authorizationResponse) {
      const userId = requireSubject(subject);
      const state = await unseal(session);
      if (
        state === null
        || Object.keys(state).sort().join() !== LINK_FLOW_KEYS.join()
        || state.link !== true
        || typeof state.expires_at !== "number"
        || !isRecord(state.flow_payload)
        || !SUBSCRIPTION_PROVIDERS.includes(state.provider as SubscriptionProvider)
      ) {
        throw invalidRequest(INVALID_SESSION);
      }
      if (state.expires_at <= Date.now() / 1000) {
        throw invalidRequest("Subscription authorization session has expired. Start again.");
      }
      const provider = state.provider as SubscriptionProvider;
      let tokens: OAuthTokens;
      try {
        tokens = await completeOAuth(provider, state.flow_payload as Record<string, string>, authorizationResponse, { fetch: deps.fetch });
      } catch (error) {
        if (error instanceof SubscriptionOAuthInputError) {
          if (error.message.includes("still pending")) return null;
          throw invalidRequest(error.message);
        }
        if (error instanceof SubscriptionOAuthProviderError) throw new HttpError(502, error.message, "provider_error");
        throw error;
      }
      if (tokens.provider !== provider) throw new Error("Subscription OAuth provider returned an invalid credential.");
      const organizationId = await run((sql) => personalOrganizationId(sql, userId));
      if (organizationId === null) throw invalidRequest("This user has no personal organization.");
      const metadata = await accountMetadata(tokens, deps.fetch);
      const { ciphertext, keyName } = await deps.cipher().encrypt(serializeCredential(tokens));
      const credentialId = await run(async (sql) => {
        if (membershipRole(await membership(sql, organizationId, userId)) === null) {
          throw new Error(`User ${userId} cannot access organization ${organizationId}.`);
        }
        return await sql.begin((tx) => storeSubscription(tx, {
          userId,
          tokens,
          metadata,
          ciphertext,
          keyName,
        }));
      });
      return { subject: userId, credentialId };
    },

    // Who a sign-in ticket the Dari app sealed names, for which state; null for anything else.
    async redeemSignIn(ticket) {
      const signIn = await unseal(ticket);
      if (signIn === null || Object.keys(signIn).sort().join() !== SIGN_IN_KEYS.join() || signIn.sign_in !== true) return null;
      const { user_id: subject, state, issued_at: issuedAt } = signIn;
      if (typeof subject !== "string" || typeof state !== "string" || !Number.isInteger(issuedAt)) {
        throw new Error("A Dari Link sign-in ticket is malformed.");
      }
      return { subject, state, issuedAt: issuedAt as number };
    },
  };
}

// The organization of any management key, and who stands behind it: an
// owner or admin of it, as on the dashboard.
async function developerKey(sql: SQL, apiKey: string): Promise<{ organizationId: string; userId: string }> {
  const auth = await authenticateApiKey(sql, apiKey, { requiredKeyType: "management" });
  if (auth === null) throw unauthenticated();
  if (!registersApps(membershipRole(await membership(sql, auth.organizationId, auth.userId)))) {
    throw new HttpError(403, "Only organization owners and admins register Dari Link apps.", "permission_denied");
  }
  return { organizationId: auth.organizationId, userId: auth.userId };
}

type Membership = { role: string | null; email: string | null };

// Only an owner or admin of an organization registers Link apps for it.
export function registersApps(role: string | null): boolean {
  return role === "OWNER" || role === "ADMIN";
}

// The user's role in a live organization (`_require_membership`); null when they have none there.
export function membershipRole(membership: Membership | null): string | null {
  if (membership === null) return null;
  if (membership.role !== null) return membership.role;
  const email = membership.email;
  return typeof email === "string" && PLATFORM_ADMIN_EMAILS.has(email.trim().toLowerCase()) ? "ADMIN" : null;
}

// The user's membership row in a live organization, with their email; null when the organization is gone.
async function membership(sql: SQL, organizationId: string, userId: string): Promise<Membership | null> {
  const [row] = await sql`
    SELECT m.role, u.email
    FROM organizations o
    LEFT JOIN organization_memberships m ON m.organization_id = o.id AND m.user_id = ${userId}
    LEFT JOIN users u ON u.id = ${userId}
    WHERE o.id = ${organizationId} AND o.deleted_at IS NULL
  `;
  return row ? { role: row.role, email: row.email } : null;
}

async function insertApp(sql: SQL, app: LinkAppRecord, owner: { organizationId: string; userId: string } | null): Promise<void> {
  await sql`
    INSERT INTO link_apps (id, organization_id, created_by_user_id, name, redirect_uris, client_secret_hash)
    VALUES (
      ${app.clientId}, ${owner?.organizationId ?? null}, ${owner?.userId ?? null}, ${app.name},
      ${JSON.stringify(app.redirectUris)}::jsonb, ${app.clientSecretHash}
    )
  `;
}

async function userIdForSupabaseSubject(sql: SQL, subject: string): Promise<string | null> {
  const [user] = await sql`SELECT id FROM users WHERE supabase_user_id = ${subject}`;
  return user ? user.id as string : null;
}

async function userPlans(sql: SQL, subject: string): Promise<LinkSubscription[]> {
  return (await sql`
    ${sql.unsafe(PLAN_COLUMNS)}
    WHERE owner_user_id = ${subject} AND scope = 'user' AND deleted_at IS NULL
    ORDER BY created_at, id
  `).map(planFrom);
}

async function plansWithIds(sql: SQL, ids: readonly string[]): Promise<LinkSubscription[]> {
  return (await sql`
    ${sql.unsafe(PLAN_COLUMNS)}
    WHERE id = ANY(${sql.array([...ids], "TEXT")}) AND scope = 'user' AND deleted_at IS NULL
    ORDER BY created_at, id
  `).map(planFrom);
}

async function removeUserPlan(sql: SQL, subject: string, credentialId: string): Promise<boolean> {
  const removed = await sql`
    UPDATE organization_credentials
    SET deleted_at = now(), updated_at = now(), updated_by_user_id = ${subject}
    WHERE id = ${credentialId} AND scope = 'user' AND owner_user_id = ${subject} AND deleted_at IS NULL
    RETURNING id
  `;
  return removed.length > 0;
}

async function insertApiKey(
  sql: SQL,
  key: { credentialId: string; userId: string; provider: string; value: string; ciphertext: string; keyName: string },
): Promise<void> {
  const { credentialId, userId, provider, value, ciphertext, keyName } = key;
  await sql`
    INSERT INTO organization_credentials (
      id, organization_id, owner_user_id, scope, name, label, provider, auth_scheme, safe_metadata,
      payload_version, migration_key, credential_kind, oauth_provider, ciphertext, kms_key_name,
      value_fingerprint, created_by_user_id, updated_by_user_id, created_at, updated_at, last_used_at, deleted_at
    ) VALUES (
      ${credentialId}, NULL, ${userId}, 'user', ${providerCredentialName(provider, credentialId)},
      ${`Key ending ${[...value].slice(-4).join("")}`}, ${provider}, 'api_key', '{}'::jsonb,
      1, NULL, 'secret', NULL, ${ciphertext}, ${keyName},
      ${sha256(value)}, ${userId}, ${userId}, now(), now(), NULL, NULL
    )
  `;
}

async function personalOrganizationId(sql: SQL, userId: string): Promise<string | null> {
  const [row] = await sql`
    SELECT id FROM organizations WHERE personal_owner_user_id = ${userId} AND deleted_at IS NULL
  `;
  return row ? row.id : null;
}

/**
 * `upsert_oauth_credential` for a new Link connection: a live subscription of
 * the same kind for the same account email is replaced; anything else is a new
 * connection under the first free name (`NAME`, `NAME_2`, ...), reviving a
 * removed row of that name, and joins the end of the order.
 */
async function storeSubscription(
  sql: SQL,
  stored: { userId: string; tokens: OAuthTokens; metadata: Record<string, string>; ciphertext: string; keyName: string },
): Promise<string> {
  const { userId, tokens } = stored;
  const records = await userCredentials(sql, userId);
  const place = subscriptionPlace(records, tokens.provider, stored.metadata);
  const known = records.find((record) => record.id === place.replace);
  // A sign-in whose workspace could not be read keeps the one the connection
  // already knew; a new connection reusing a removed one's name knows none.
  const metadata = JSON.stringify(
    known !== undefined && stored.metadata.workspace_id === undefined
      ? {
        ...stored.metadata,
        ...(known.workspace_id === null ? {} : { workspace_id: known.workspace_id }),
        ...(known.workspace_name === null ? {} : { workspace_name: known.workspace_name }),
      }
      : stored.metadata,
  );
  const fingerprint = sha256(tokens.accessToken);
  if (place.replace !== undefined) {
    await sql`
      UPDATE organization_credentials
      SET credential_kind = 'oauth', oauth_provider = ${tokens.provider}, ciphertext = ${stored.ciphertext},
        kms_key_name = ${stored.keyName}, value_fingerprint = ${fingerprint}, safe_metadata = ${metadata}::jsonb,
        updated_by_user_id = ${userId}, updated_at = now(), deleted_at = NULL
      WHERE id = ${place.replace}
    `;
    return place.replace;
  }
  const name = place.name;
  // A revived name is a new connection: none of the removed one's state carries over.
  const id = place.revive ?? newId("cred");
  await sql`
    INSERT INTO organization_credentials (
      id, organization_id, owner_user_id, scope, name, created_by_user_id,
      credential_kind, oauth_provider, ciphertext, kms_key_name, value_fingerprint, safe_metadata, updated_by_user_id,
      created_at, updated_at, last_used_at, unavailable_until, unavailable_reason, model_holds,
      subscription_activated_at, auto_redeem_resets, label, deleted_at
    ) VALUES (
      ${id}, NULL, ${userId}, 'user', ${name}, ${userId},
      'oauth', ${tokens.provider}, ${stored.ciphertext}, ${stored.keyName}, ${fingerprint}, ${metadata}::jsonb, ${userId},
      now(), now(), NULL, NULL, NULL, '{}'::jsonb,
      NULL, false, NULL, NULL
    )
    ON CONFLICT (id) DO UPDATE SET
      credential_kind = excluded.credential_kind, oauth_provider = excluded.oauth_provider,
      ciphertext = excluded.ciphertext, kms_key_name = excluded.kms_key_name,
      value_fingerprint = excluded.value_fingerprint, safe_metadata = excluded.safe_metadata,
      updated_by_user_id = excluded.updated_by_user_id, created_at = excluded.created_at,
      updated_at = excluded.updated_at, last_used_at = NULL, unavailable_until = NULL, unavailable_reason = NULL,
      model_holds = excluded.model_holds, subscription_activated_at = NULL, auto_redeem_resets = false,
      label = NULL, deleted_at = NULL
  `;
  return id;
}

type CredentialRecord = {
  id: string;
  name: string;
  live: boolean;
  credential_kind: string;
  oauth_provider: string | null;
  account_email: string | null;
  workspace_id: string | null;
  workspace_name: string | null;
  plan: string | null;
};

// Every credential row the user owns, removed ones included.
async function userCredentials(sql: SQL, userId: string): Promise<CredentialRecord[]> {
  return await sql`
    SELECT id, name, deleted_at IS NULL AS live, credential_kind, oauth_provider, safe_metadata->>'account_email' AS account_email,
      safe_metadata->>'workspace_id' AS workspace_id, safe_metadata->>'workspace_name' AS workspace_name,
      safe_metadata->>'plan' AS plan
    FROM organization_credentials
    WHERE scope = 'user' AND owner_user_id = ${userId}
  ` as CredentialRecord[];
}

/**
 * Where a new connection goes among the user's credentials: replacing their
 * live subscription of the same kind and account, or else under the first
 * free name, reviving the removed row of that name if there is one.
 */
export function subscriptionPlace(
  records: readonly CredentialRecord[],
  provider: SubscriptionProvider,
  metadata: Record<string, string>,
): { replace: string; name?: undefined; revive?: undefined } | { replace?: undefined; name: string; revive: string | undefined } {
  const byName = new Map(records.map((record) => [record.name, record]));
  const same = records.find((record) =>
    record.live && record.credential_kind === "oauth" && record.oauth_provider === provider
    && sameSubscriptionAccount(record, metadata));
  if (same !== undefined) return { replace: same.id };
  const base = SUBSCRIPTION_CREDENTIAL_NAMES[provider];
  let name = base;
  for (let index = 2; byName.get(name)?.live; index++) name = `${base}_${index}`;
  return { name, revive: byName.get(name)?.id };
}

/**
 * `_same_subscription_account`: whether a sign-in is the account a stored
 * connection holds. One email can belong to several ChatGPT workspaces or
 * Claude organizations, each its own subscription, so the workspace decides
 * when the connection knows it; one saved before workspaces were recorded
 * falls back to its email, and to whether it is a personal plan when both
 * sides say, so a Team sign-in never takes over a personal one.
 */
function sameSubscriptionAccount(record: CredentialRecord, metadata: Record<string, string>): boolean {
  // A sign-in whose workspace could not be read never takes over a connection
  // that knows its own: it may be another workspace.
  if (record.workspace_id !== null) return record.workspace_id === metadata.workspace_id;
  if (metadata.account_email === undefined || record.account_email !== metadata.account_email) return false;
  const personal = record.workspace_name !== null
    ? record.workspace_name === "Personal"
    : record.plan === null ? null : PERSONAL_PLANS.has(record.plan);
  return personal === null || metadata.workspace_name === undefined || personal === (metadata.workspace_name === "Personal");
}

// Plan labels older connections stored for a personal account.
const PERSONAL_PLANS = new Set(["Free", "Go", "Plus", "Pro", "Max", "Ultra"]);

// A plan row, with its hold only while it lasts.
const PLAN_COLUMNS = `
  SELECT id, name, label, provider, oauth_provider, safe_metadata,
    CASE WHEN unavailable_until > now()
      THEN replace(to_char(unavailable_until AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'), '.000000Z', 'Z')
    END AS unavailable_until
  FROM organization_credentials`;

// The control plane marks an API key by kind `api_key` and the provider it is
// a key for; the gateway calls its provider `api_key` and names it.
function planFrom(row: Record<string, any>): LinkSubscription {
  const provider: string = row.oauth_provider ?? row.provider ?? "";
  const apiKey = row.oauth_provider === null;
  const metadata: Record<string, unknown> = isRecord(row.safe_metadata) ? row.safe_metadata : {};
  return {
    id: row.id,
    provider: apiKey ? "api_key" : provider,
    ...(apiKey ? { apiKeyProvider: provider } : {}),
    name: apiKey ? linkKeyProviderName(provider) : row.name,
    label: row.label,
    accountEmail: typeof metadata.account_email === "string" ? metadata.account_email : null,
    unavailableUntil: row.unavailable_until,
    usage: usageWindows(metadata, Date.now() * 1000),
  };
}

/**
 * The windows the plan last reported that have not reset, shortest first
 * (`current_subscription_usage`). Usage reported without per-window detail
 * has only its binding window, which still counts against a plan's share
 * limit, so it is one window here. Times are microseconds.
 */
export function usageWindows(metadata: Record<string, unknown>, now: number): LinkUsageWindow[] {
  const utilization = Number(metadata.usage_utilization);
  if (metadata.usage_utilization === undefined || metadata.usage_resets_at === undefined || Number.isNaN(utilization)) {
    return [];
  }
  const resetsAt = parseIsoUs(String(metadata.usage_resets_at));
  if (Number.isNaN(resetsAt)) return [];
  const reported: unknown = JSON.parse(typeof metadata.usage_windows === "string" ? metadata.usage_windows : "[]");
  if (!Array.isArray(reported) || reported.length === 0) {
    if (resetsAt <= now) return [];
    return [{ minutes: Math.max(1, Math.ceil((resetsAt - now) / 60e6)), utilization, resetsAt: pydanticIsoUs(resetsAt) }];
  }
  return reported
    .filter(isRecord)
    .map((item) => ({
      modelFamily: item.model_family ?? null,
      minutes: Math.trunc(Number(item.minutes)),
      utilization: Number(item.utilization),
      resetsAt: parseIsoUs(String(item.resets_at)),
    }))
    .filter((window) => window.resetsAt > now)
    .sort((a, b) => a.minutes - b.minutes || String(a.modelFamily ?? "").localeCompare(String(b.modelFamily ?? "")))
    .map((window) => {
      // The only model family a plan reports its own window for.
      if (window.modelFamily !== null && window.modelFamily !== "fable") {
        throw new Error(`Unknown subscription usage model family ${JSON.stringify(window.modelFamily)}.`);
      }
      return {
        ...(window.modelFamily === "fable" ? { modelFamily: "fable" as const } : {}),
        minutes: window.minutes,
        utilization: window.utilization,
        resetsAt: pydanticIsoUs(window.resetsAt),
      };
    });
}

const CODEX_ACCOUNT_CLAIM = "https://api.openai.com/auth";
const CLAUDE_PROFILE_URL = "https://api.anthropic.com/api/oauth/profile";
const CLAUDE_PLANS: Record<string, string> = {
  claude_pro: "Pro",
  claude_max: "Max",
  claude_team: "Team",
  claude_enterprise: "Enterprise",
};

/**
 * The display-only account details stored with a subscription
 * (`SubscriptionOAuthCredential.safe_metadata()`): the email, the ChatGPT
 * workspace or Claude organization signed in to, and for ChatGPT and Claude
 * Code the plan (and ChatGPT's paid-through date).
 */
async function accountMetadata(tokens: OAuthTokens, fetch: OAuthFetch): Promise<Record<string, string>> {
  const metadata: Record<string, string> = {};
  if (tokens.accountEmail) metadata.account_email = tokens.accountEmail;
  if (tokens.provider === "openai_codex") {
    const auth = jwtClaims(tokens.accessToken)?.[CODEX_ACCOUNT_CLAIM];
    const plan = isRecord(auth) ? auth.chatgpt_plan_type : undefined;
    if (typeof plan === "string" && plan) metadata.plan = pythonTitle(plan);
    if (isRecord(auth)) {
      const renews = paidThrough(auth.chatgpt_subscription_active_until);
      if (renews !== null) metadata.renews_at = renews;
    }
    if (tokens.accountId) {
      metadata.workspace_id = tokens.accountId;
      const name = typeof plan === "string" && CODEX_PERSONAL_PLANS.has(plan)
        ? "Personal"
        : await codexWorkspaceName(tokens.accessToken, tokens.accountId, fetch);
      if (name) metadata.workspace_name = name;
    }
  }
  if (tokens.provider === "anthropic_claude_code") {
    // Claude Code reads the plan and organization from this profile, not the
    // token; display metadata never stops a subscription from being stored.
    try {
      const response = await fetch(CLAUDE_PROFILE_URL, {
        method: "GET",
        headers: { Accept: "application/json", Authorization: `Bearer ${tokens.accessToken}`, "anthropic-beta": "oauth-2025-04-20" },
        signal: AbortSignal.timeout(30_000),
      });
      if (!response.ok) throw new Error(`status ${response.status}`);
      const profile: unknown = await response.json();
      const organization = isRecord(profile) && isRecord(profile.organization) ? profile.organization : {};
      const type = organization.organization_type;
      const planType = typeof type === "string" ? CLAUDE_PLANS[type] : undefined;
      // Claude names some plans differently from their type: a claude_max organization can be on Ultra.
      const display = organization.plan_display_name;
      const plan = typeof display === "string" && display ? display : planType;
      if (plan) metadata.plan = plan;
      if (typeof organization.uuid === "string" && organization.uuid) metadata.workspace_id = organization.uuid;
      // A personal plan's organization is named for the email; say Personal.
      const name = planType === "Pro" || planType === "Max" ? "Personal" : organization.name;
      if (typeof name === "string" && name) metadata.workspace_name = name;
    } catch {
      console.warn("Anthropic subscription profile unavailable; plan not stored.");
    }
  }
  return metadata;
}

// ChatGPT plans of a personal account rather than a shared workspace.
const CODEX_PERSONAL_PLANS = new Set(["free", "go", "plus", "pro"]);
// ChatGPT's own list of the workspaces a login belongs to, with their names.
const CODEX_ACCOUNTS_URL = "https://chatgpt.com/backend-api/accounts/check/v4-2023-04-27";

/** A shared ChatGPT workspace's name. Display only: a failed lookup leaves it out. */
async function codexWorkspaceName(accessToken: string, workspaceId: string, fetch: OAuthFetch): Promise<string | undefined> {
  try {
    const response = await fetch(CODEX_ACCOUNTS_URL, {
      method: "GET",
      headers: { Accept: "application/json", Authorization: `Bearer ${accessToken}`, "chatgpt-account-id": workspaceId },
      signal: AbortSignal.timeout(10_000),
    });
    if (!response.ok) throw new Error(`status ${response.status}`);
    const payload: unknown = await response.json();
    const accounts = isRecord(payload) ? payload.accounts : undefined;
    const entry = isRecord(accounts) ? accounts[workspaceId] : undefined;
    const account = isRecord(entry) ? entry.account : undefined;
    const name = isRecord(account) ? account.name : undefined;
    return typeof name === "string" && name ? name : undefined;
  } catch {
    console.warn("OpenAI workspace lookup failed; workspace name not stored.");
    return undefined;
  }
}

/** `serialize_subscription_oauth_credential`: the encrypted bundle the control plane reads. */
export function serializeCredential(tokens: OAuthTokens): string {
  return `{"access_token":${pythonString(tokens.accessToken)},"account_id":${tokens.accountId === null ? "null" : pythonString(tokens.accountId)},`
    + `"expires_at":${pythonFloat(tokens.expiresAt.getTime() / 1000)},"provider":${pythonString(tokens.provider)},`
    + `"refresh_token":${pythonString(tokens.refreshToken)},"version":1}`;
}

function jwtClaims(token: string): Record<string, unknown> | null {
  const part = token.split(".")[1];
  if (!part) return null;
  try {
    const claims: unknown = JSON.parse(Buffer.from(part, "base64url").toString("utf8"));
    return isRecord(claims) ? claims : null;
  } catch {
    return null;
  }
}

function paidThrough(value: unknown): string | null {
  let time: number | null = null;
  if (typeof value === "string" && value) time = parseIsoUs(value);
  else if (typeof value === "number") time = value * 1e6;
  return time === null || Number.isNaN(time) ? null : pythonIsoUs(time);
}

// Python's str.title(): every letter after a non-letter is upper-cased.
function pythonTitle(value: string): string {
  return value.toLowerCase().replace(/(^|[^a-z])([a-z])/g, (_, before: string, letter: string) => before + letter.toUpperCase());
}

/** An ISO timestamp (no offset means UTC, as `normalize_utc` reads it) as epoch microseconds. */
function parseIsoUs(value: string): number {
  const match = /^(.*T\d{2}:\d{2}:\d{2})(?:\.(\d{1,6}))?(Z|[+-]\d{2}:?\d{2})?$/.exec(value.trim());
  if (!match) return NaN;
  const seconds = Date.parse(`${match[1]}${match[3] ?? "Z"}`);
  return seconds * 1000 + Number((match[2] ?? "").padEnd(6, "0"));
}

/** `datetime.isoformat()` of a UTC time: `+00:00`, microseconds only when not zero. */
function pythonIsoUs(value: number): string {
  return isoUs(value, "+00:00");
}

/** A UTC time as pydantic writes it in a response: `Z`, microseconds only when not zero. */
function pydanticIsoUs(value: number): string {
  return isoUs(value, "Z");
}

function isoUs(value: number, zone: string): string {
  const micros = Math.round(value);
  const base = new Date(Math.floor(micros / 1e6) * 1000).toISOString().slice(0, 19);
  const fraction = ((micros % 1_000_000) + 1_000_000) % 1_000_000;
  return `${base}${fraction === 0 ? "" : `.${String(fraction).padStart(6, "0")}`}${zone}`;
}

// Python writes a float with a decimal point even when it is whole.
function pythonFloat(value: number): string {
  return Number.isInteger(value) ? `${value}.0` : String(value);
}

// A JSON string as Python's json.dumps writes it: non-ASCII escaped.
function pythonString(value: string): string {
  return JSON.stringify(value).replace(/[\u0080-￿]/g, (char) => `\\u${char.charCodeAt(0).toString(16).padStart(4, "0")}`);
}

// `_provider_credential_name`: PROVIDER_<PROVIDER>_<last 12 of the id>.
function providerCredentialName(provider: string, credentialId: string): string {
  const normalized = provider.toUpperCase().replace(/[^A-Z0-9]+/g, "_").replace(/^_+|_+$/g, "");
  const suffix = credentialId.toUpperCase().replace(/[^A-Z0-9]+/g, "").slice(-12);
  return `PROVIDER_${normalized}_${suffix}`;
}

function sha256(value: string): string {
  return createHash("sha256").update(value, "utf8").digest("hex");
}

// Every hosted Link page that adds a plan is signed in, so a user is always named.
function requireSubject(subject: string | null): string {
  if (subject === null) throw new Error("A hosted Dari Link plan needs a signed-in user.");
  return subject;
}

function unauthenticated(): HttpError {
  return new HttpError(401, "Missing or invalid Dari API key.", "authentication_error");
}

function invalidRequest(message: string): HttpError {
  return new HttpError(400, message, "invalid_request");
}
