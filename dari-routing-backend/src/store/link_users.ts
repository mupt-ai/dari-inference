import { createHash } from "node:crypto";
import type { SQL } from "bun";
import { isRecord } from "@mupt-ai/dari-router/policy-engine";
import { HttpError } from "@mupt-ai/dari-gateway/http/errors";
import type { LinkAppRecord } from "@mupt-ai/dari-gateway/link/grants";
import { linkKeyProviderName } from "@mupt-ai/dari-gateway/link/key_providers";
import type { LinkUsers } from "@mupt-ai/dari-gateway/link/service";
import type { LinkSignIn, LinkSubscription, LinkUsageWindow } from "@mupt-ai/dari-gateway/platform/platform";
import { checkProviderKey } from "@mupt-ai/dari-gateway/providers/key_check";
import type { OAuthFetch } from "@mupt-ai/dari-gateway/self_host/subscriptions/oauth";

import { authenticateApiKey } from "../auth/api_keys";
import { InvalidSupabaseToken, type SupabaseJwtVerifier } from "../auth/supabase_jwt";
import type { CredentialCipher } from "../credentials/cipher";
import type { RoutingDb } from "../db/client";
import { newId } from "../db/ids";

/** What a user's Link pages and management keys need from the control plane's rows. */
export type LinkUserStore = Pick<
  LinkUsers,
  | "registerApp" | "manager" | "plans" | "plansWithIds" | "addKey" | "removePlan"
> & { redeemSignIn: LinkSignIn["redeem"] };

export type LinkUserDeps = {
  db: () => RoutingDb;
  /** The control plane's credential cipher; `keyName` is the key it seals with. */
  cipher: () => CredentialCipher & { keyName: string };
  verifyJwt: () => SupabaseJwtVerifier;
  fetch: OAuthFetch;
};

// Platform admins act as an admin of any organization (`ADMIN_EMAILS`).
const PLATFORM_ADMIN_EMAILS = new Set(["avyay@mupt.ai", "ben@mupt.ai"]);
const PROVIDER_PATTERN = /^[a-z][a-z0-9_.-]{0,119}$/;
const SIGN_IN_KEYS = ["issued_at", "sign_in", "state", "user_id", "version"];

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

/** An ISO timestamp (no offset means UTC, as `normalize_utc` reads it) as epoch microseconds. */
function parseIsoUs(value: string): number {
  const match = /^(.*T\d{2}:\d{2}:\d{2})(?:\.(\d{1,6}))?(Z|[+-]\d{2}:?\d{2})?$/.exec(value.trim());
  if (!match) return NaN;
  const seconds = Date.parse(`${match[1]}${match[3] ?? "Z"}`);
  return seconds * 1000 + Number((match[2] ?? "").padEnd(6, "0"));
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
