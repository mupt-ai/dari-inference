import { createHash } from "node:crypto";
import type { SQL } from "bun";
import { isRecord } from "@mupt-ai/dari-router/policy-engine";
import { HttpError } from "@mupt-ai/dari-gateway/http/errors";
import type { LinkAppRecord } from "@mupt-ai/dari-gateway/link/grants";
import { linkKeyProviderName } from "@mupt-ai/dari-gateway/link/key_providers";
import type { LinkUsers } from "@mupt-ai/dari-gateway/link/service";
import type {
  LinkConnect,
  LinkDevice,
  LinkDevicePairing,
  LinkPlanAdded,
  LinkSignIn,
  LinkSubscription,
  LinkUsageWindow,
} from "@mupt-ai/dari-gateway/platform/platform";
import { checkProviderKey } from "@mupt-ai/dari-gateway/providers/key_check";
import { isDevicePlanKind } from "@mupt-ai/dari-gateway/models/subscriptions";
import type { SubscriptionKind } from "@mupt-ai/dari-gateway/types";
import { isApprovalPending, type OAuthFetch } from "@mupt-ai/dari-gateway/self_host/subscriptions/oauth";

import { authenticateApiKey } from "../auth/api_keys";
import { InvalidSupabaseToken, type SupabaseJwtVerifier } from "../auth/supabase_jwt";
import type { CredentialCipher } from "../credentials/cipher";
import type { RoutingDb } from "../db/client";
import { newId } from "../db/ids";
import { callDevice, type LinkRelay } from "../relay/client";
import {
  createPairing,
  deletePlan,
  devicePlansWithIds,
  isoOrNull,
  revokeDevice,
  upsertPlan,
  userDevice,
  userDevicePlan,
  userDevicePlans,
  renameDevice,
  userDevices,
} from "./link_devices";

/** What a user's Link pages and management keys need from the control plane's rows. */
export type LinkUserStore = Required<Pick<
  LinkUsers,
  | "registerApp" | "manager" | "plans" | "plansWithIds" | "addKey" | "startConnect" | "completeConnect"
  | "removePlan"
>> & {
  redeemSignIn: LinkSignIn["redeem"];
  devices(subject: string): Promise<LinkDevice[]>;
  pairDevice(subject: string): Promise<LinkDevicePairing>;
  removeDevice(subject: string, deviceId: string): Promise<boolean>;
  renameDevice(subject: string, deviceId: string, name: string): Promise<boolean>;
};

export type LinkUserDeps = {
  db: () => RoutingDb;
  /** The control plane's credential cipher; `keyName` is the key it seals with. */
  cipher: () => CredentialCipher & { keyName: string };
  verifyJwt: () => SupabaseJwtVerifier;
  fetch: OAuthFetch;
  /** Where users' computers are reached; throws 503 when unconfigured. */
  relay: () => LinkRelay;
  /** The device kinds Link offers and serves (`DARI_LINK_DEVICE_KINDS`). */
  deviceKinds: () => readonly SubscriptionKind[];
  /** The routing service's public base URL, which a computer pairs with; throws 503 when unconfigured. */
  publicUrl: () => string;
};

// Where a Mac gets the Dari app, and the install that pairs as it installs.
const MAC_DOWNLOAD_URL = "https://dari.dev/download/mac";
const INSTALL_SCRIPT_URL = "https://dari.dev/install.sh";
const PROD_ROUTING_URL = "https://routing.dari.dev";
// A sign-in running on one of the user's computers: `device.<base64url JSON {device, token}>`.
const DEVICE_SESSION_PREFIX = "device.";
const DEVICE_PLAN_PREFIX = "ldp_";
const INVALID_SESSION = "Invalid subscription authorization session.";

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

  // A device plan's sign-in, started on the user's computer seen most
  // recently: the computer opens the provider's page itself where it can.
  const startDeviceConnect = async (kind: SubscriptionKind, subject: string | null): Promise<LinkConnect> => {
    if (!isDevicePlanKind(kind) || !deps.deviceKinds().includes(kind)) {
      throw invalidRequest("Dari Link does not connect that kind of plan now.");
    }
    const userId = requireSubject(subject);
    const devices = await run((sql) => userDevices(sql, userId));
    if (devices.length === 0) throw deviceRequired();
    const device = devices.find((candidate) => candidate.online);
    if (device === undefined) throw deviceOffline(devices[0]!);
    // A ChatGPT plan signs in with Sign in with ChatGPT: the computer opens
    // the browser and finishes there, with no code for the user to carry.
    const response = await callDevice(deps.relay(), deps.fetch, device.id, "POST", "/v1/subscriptions/oauth/sessions", {
      provider: kind,
      ...(kind === "openai_codex" ? { sign_in: "chatgpt" } : {}),
    });
    if (response.status === 503) throw deviceOffline(device);
    if (!response.ok) throw await deviceRefusal(response);
    const started = await response.json() as { session_token: string; authorization_url: string; user_code: string | null };
    return {
      session: `${DEVICE_SESSION_PREFIX}${Buffer.from(JSON.stringify({ device: device.id, token: started.session_token })).toString("base64url")}`,
      authorizationUrl: started.authorization_url,
      userCode: started.user_code ?? null,
      onDevice: { device },
    };
  };

  // Finish a sign-in on the user's computer: null while it still waits on
  // the user, then the plan it added.
  const completeDeviceConnect = async (
    subject: string | null,
    session: string,
    authorizationResponse: string,
  ): Promise<LinkPlanAdded | null> => {
    const userId = requireSubject(subject);
    let started: { device?: unknown; token?: unknown };
    try {
      started = JSON.parse(Buffer.from(session.slice(DEVICE_SESSION_PREFIX.length), "base64url").toString("utf8"));
    } catch {
      throw invalidRequest(INVALID_SESSION);
    }
    if (!isRecord(started) || typeof started.device !== "string" || typeof started.token !== "string") {
      throw invalidRequest(INVALID_SESSION);
    }
    const deviceId = started.device;
    // Only the computer's own user finishes a sign-in on it.
    const device = await run((sql) => userDevice(sql, userId, deviceId));
    if (device === null) throw invalidRequest(INVALID_SESSION);
    const response = await callDevice(deps.relay(), deps.fetch, device.id, "POST", "/v1/subscriptions/oauth/sessions/complete", {
      session_token: started.token,
      authorization_response: authorizationResponse,
    });
    if (response.status === 202) return null;
    if (response.status === 503) throw deviceOffline(device);
    if (!response.ok) {
      const refusal = await deviceRefusal(response);
      // A gateway from before it answered 202 says so in words while the
      // user has not approved a code yet.
      if (isApprovalPending(refusal.message)) return null;
      throw refusal;
    }
    const plan = await response.json() as {
      id: string;
      name: string;
      label: string | null;
      oauth_provider: string;
      safe_metadata?: { account_email?: string };
    };
    const credentialId = await run((sql) => upsertPlan(sql, { id: device.id, userId }, {
      id: plan.id,
      provider: plan.oauth_provider,
      name: plan.name,
      label: plan.label,
      account_email: plan.safe_metadata?.account_email ?? null,
      unavailable_until: null,
      usage: [],
      last_used_at: null,
    }));
    return { subject: userId, credentialId };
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

    // Plans held here and API keys, then the plans on the user's computers.
    plans: (subject) => run(async (sql) => [...await userPlans(sql, subject), ...await userDevicePlans(sql, subject)]),

    async plansWithIds(ids) {
      if (ids.length === 0) return [];
      return await run(async (sql) => [...await plansWithIds(sql, ids), ...await devicePlansWithIds(sql, ids)]);
    },

    // Forget one of the user's plans or keys; their grants are untouched.
    async removePlan(subject, credentialId) {
      if (!credentialId.startsWith(DEVICE_PLAN_PREFIX)) return await run((sql) => removeUserPlan(sql, subject, credentialId));
      const plan = await run((sql) => userDevicePlan(sql, subject, credentialId));
      if (plan === null) return false;
      // The computer signs the plan out. One that is offline would report the
      // plan again when it reconnects, so it has to be online for this.
      const response = await callDevice(
        deps.relay(), deps.fetch, plan.deviceId, "DELETE", `/v1/subscriptions/${encodeURIComponent(plan.localId)}?scope=user`,
      );
      if (response.status === 503) {
        const device = (await run((sql) => userDevices(sql, subject))).find((candidate) => candidate.id === plan.deviceId);
        throw deviceOffline(device ?? { id: plan.deviceId, name: "Your computer", online: false });
      }
      if (!response.ok && response.status !== 404) throw await deviceRefusal(response);
      await run((sql) => deletePlan(sql, credentialId));
      return true;
    },

    devices: (subject) => run((sql) => userDevices(sql, subject)),

    async pairDevice(subject) {
      const publicUrl = deps.publicUrl();
      const { code, expiresAt } = await run((sql) => createPairing(sql, subject));
      return {
        code,
        expiresAt: expiresAt.toISOString(),
        appUrl: `dari://pair?code=${encodeURIComponent(code)}&url=${encodeURIComponent(publicUrl)}`,
        downloadUrl: MAC_DOWNLOAD_URL,
        // Prod is the CLI's default; any other Dari is named, so the computer pairs with it.
        command: `curl -fsSL ${INSTALL_SCRIPT_URL} | bash -s -- --pair ${code}`
          + (publicUrl === PROD_ROUTING_URL ? "" : ` --url ${publicUrl}`),
      };
    },

    removeDevice: (subject, deviceId) => run((sql) => revokeDevice(sql, subject, deviceId)),
    renameDevice: (subject, deviceId, name) => run((sql) => renameDevice(sql, subject, deviceId, name)),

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

    // Every plan signs in on the user's own computer.
    startConnect: (kind, subject) => startDeviceConnect(kind, subject),

    async completeConnect(subject, session, authorizationResponse) {
      if (!session.startsWith(DEVICE_SESSION_PREFIX)) throw invalidRequest(INVALID_SESSION);
      return await completeDeviceConnect(subject, session, authorizationResponse);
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
  SELECT id, name, label, provider, oauth_provider, safe_metadata, last_used_at,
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
    lastUsedAt: isoOrNull(row.last_used_at),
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

function deviceRequired(): HttpError {
  return new HttpError(409, "Pair a computer with Dari to connect this plan.", "link_device_required");
}

function deviceOffline(device: LinkDevice): HttpError {
  return new HttpError(409, `Open Dari on ${device.name} to continue.`, "link_device_offline");
}

// What a computer answered when it refused a call: its own words and status.
async function deviceRefusal(response: Response): Promise<HttpError> {
  const body: unknown = await response.json().catch(() => null);
  const detail = isRecord(body) ? body.detail ?? (isRecord(body.error) ? body.error.message : undefined) : undefined;
  const message = typeof detail === "string" && detail.trim() ? detail : "The computer could not do that.";
  if (response.status === 400 || response.status === 404) return invalidRequest(message);
  if (response.status === 409) return new HttpError(409, message, "conflict_error");
  return new HttpError(502, message, "provider_error");
}

function unauthenticated(): HttpError {
  return new HttpError(401, "Missing or invalid Dari API key.", "authentication_error");
}

function invalidRequest(message: string): HttpError {
  return new HttpError(400, message, "invalid_request");
}
