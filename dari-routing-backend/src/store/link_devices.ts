import { createHash, randomBytes, randomInt } from "node:crypto";
import type { SQL } from "bun";
import { HttpError } from "@mupt-ai/dari-gateway/http/errors";
import { isDevicePlanKind } from "@mupt-ai/dari-gateway/models/subscriptions";
import type { LinkDevice, LinkSubscription, LinkUsageWindow } from "@mupt-ai/dari-gateway/platform/platform";
import { isRecord } from "@mupt-ai/dari-router/policy-engine";

import { newId } from "../db/ids";

/**
 * Dari Link's device plans on hosted Dari: the computers users pair to Link
 * (`link_devices`), the plans each reports over the relay
 * (`link_device_plans`), and the one-time codes that pair them
 * (`link_device_pairings`). A plan's tokens stay on its computer; these rows
 * hold only what the computer reports about it.
 */

/** A device is online while connected and seen within this long. */
export const ONLINE_WINDOW_SECONDS = 75;
const PAIRING_TTL_MS = 10 * 60_000;
// Crockford base32: no I, L, O, or U, so a code read aloud is not misread.
const CODE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ";
const MAX_PLANS = 64;
const MAX_TEXT = 512;
const MAX_WINDOWS = 16;

export const DEVICE_TOKEN_PREFIX = "ldv_";

/** What a computer says about itself when it pairs or connects. */
export type DeviceIdentity = { id: string; name: string; platform: string | null; version: string | null };

/** A plan as a computer reports it in a `plans` frame. */
export type ReportedPlan = {
  id: string;
  provider: string;
  name: string;
  label: string | null;
  account_email: string | null;
  unavailable_until: string | null;
  usage: Array<{ model_family?: string; minutes: number; utilization: number; resets_at: string }>;
  // When it last served; computers before it was reported send none.
  last_used_at: string | null;
};

/** A granted device plan, as resolve reads it. */
export type GrantedDevicePlan = {
  id: string;
  deviceId: string;
  localId: string;
  provider: string;
  label: string | null;
  accountEmail: string | null;
  deviceName: string;
  online: boolean;
  /** When the plan's hold ends, while it lasts. */
  unavailableUntil: string | null;
};

export function sha256(value: string): string {
  return createHash("sha256").update(value, "utf8").digest("hex");
}

/** A new pairing code, as `K7Q-4XP`. */
export function newPairingCode(): string {
  const chars = Array.from({ length: 6 }, () => CODE_ALPHABET[randomInt(CODE_ALPHABET.length)]!);
  return `${chars.slice(0, 3).join("")}-${chars.slice(3).join("")}`;
}

/** A typed code as stored: uppercase, no separators, Crockford's lookalikes read as their digit. */
export function normalizePairingCode(code: string): string {
  return code.toUpperCase().replace(/[\s-]/g, "").replace(/O/g, "0").replace(/[IL]/g, "1");
}

/** A pairing code for `userId`, good once for ten minutes. */
export async function createPairing(sql: SQL, userId: string, now = new Date()): Promise<{ code: string; expiresAt: Date }> {
  const code = newPairingCode();
  const expiresAt = new Date(now.getTime() + PAIRING_TTL_MS);
  await sql`
    INSERT INTO link_device_pairings (code_hash, user_id, expires_at)
    VALUES (${sha256(normalizePairingCode(code))}, ${userId}, ${expiresAt.toISOString()})
  `;
  return { code, expiresAt };
}

/**
 * Redeem a pairing code for the computer `device`: it becomes (or stays) the
 * code's user's, with a new device token, which replaces any it had. A
 * computer paired to another user is refused while that pairing stands.
 */
export async function redeemPairing(
  sql: SQL,
  code: string,
  device: DeviceIdentity,
): Promise<{ token: string; userId: string; email: string | null }> {
  const token = `${DEVICE_TOKEN_PREFIX}${randomBytes(32).toString("base64url")}`;
  const codeHash = sha256(normalizePairingCode(code));
  // Refusals are returned out of the transaction and thrown after it: an
  // error thrown inside Bun's `sql.begin` also escapes as an unhandled
  // rejection, which ends the process.
  const result = await sql.begin(async (tx) => {
    const [pairing] = await tx`
      UPDATE link_device_pairings SET redeemed_at = now()
      WHERE code_hash = ${codeHash} AND redeemed_at IS NULL AND expires_at > now()
      RETURNING user_id
    `;
    if (!pairing) return "expired" as const;
    const userId: string = pairing.user_id;
    const [existing] = await tx`SELECT user_id, revoked_at FROM link_devices WHERE id = ${device.id} FOR UPDATE`;
    if (existing && existing.user_id !== userId) {
      if (existing.revoked_at === null) {
        // Not redeemed after all: the code still pairs another computer.
        await tx`UPDATE link_device_pairings SET redeemed_at = NULL WHERE code_hash = ${codeHash}`;
        return "taken" as const;
      }
      // A computer its last user removed starts over: none of their plans carry over.
      await tx`DELETE FROM link_device_plans WHERE device_id = ${device.id}`;
    }
    await tx`
      INSERT INTO link_devices (id, user_id, name, platform, version, token_hash)
      VALUES (${device.id}, ${userId}, ${device.name}, ${device.platform}, ${device.version}, ${sha256(token)})
      ON CONFLICT (id) DO UPDATE SET
        user_id = excluded.user_id, name = excluded.name, platform = excluded.platform, version = excluded.version,
        -- The last user's name for it is not the next user's.
        display_name = CASE WHEN link_devices.user_id = excluded.user_id THEN link_devices.display_name END,
        token_hash = excluded.token_hash, revoked_at = NULL, connected = false, connection_id = NULL
    `;
    await tx`UPDATE link_device_pairings SET device_id = ${device.id} WHERE code_hash = ${codeHash}`;
    const [user] = await tx`SELECT email FROM users WHERE id = ${userId}`;
    return { token, userId, email: (user?.email as string | null | undefined) ?? null };
  });
  if (result === "expired") throw new HttpError(400, "That pairing code is wrong or has expired. Get a new one.", "invalid_request");
  if (result === "taken") {
    throw new HttpError(409, "This computer is paired to another Dari account. Unpair it there first.", "conflict_error");
  }
  return result;
}

/** The live device a device token belongs to; null for any other token. */
export async function deviceForToken(sql: SQL, token: string): Promise<{ id: string; userId: string } | null> {
  const [row] = await sql`
    SELECT id, user_id FROM link_devices WHERE token_hash = ${sha256(token)} AND revoked_at IS NULL
  `;
  return row ? { id: row.id, userId: row.user_id } : null;
}

/**
 * A computer signed in with its user's Dari key: their device from its first
 * connection on. Refused (403) when the gateway is another user's or the user
 * removed it; pairing it again brings it back.
 */
export async function registerKeyDevice(sql: SQL, userId: string, device: DeviceIdentity): Promise<void> {
  const [row] = await sql`
    INSERT INTO link_devices (id, user_id, name, platform, version)
    VALUES (${device.id}, ${userId}, ${device.name}, ${device.platform}, ${device.version})
    ON CONFLICT (id) DO UPDATE SET name = excluded.name, version = excluded.version
    WHERE link_devices.user_id = excluded.user_id AND link_devices.revoked_at IS NULL
    RETURNING id
  `;
  if (!row) throw new HttpError(403, "This computer is not paired to this Dari account.", "permission_denied");
}

/** A relay connection's hold on a device: who it is for, and which connection. */
export type DeviceConnection = { id: string; userId: string; tokenHash: string | null; connectionId: string };

// The computer is still this user's, under this token. A connection made with
// the user's Dari key has no token, so one re-paired to someone else is told
// apart by its user.
const stillPaired = (sql: SQL, device: DeviceConnection) => sql`
  id = ${device.id} AND user_id = ${device.userId} AND revoked_at IS NULL
  AND (${device.tokenHash}::text IS NULL OR token_hash = ${device.tokenHash})
`;

/**
 * A connection opened: the device is connected, held by this connection, with
 * its current name and version. False when the device is no longer paired
 * this way, so the connection must close.
 */
export async function connectDevice(
  sql: SQL,
  device: DeviceConnection,
  identity: Pick<DeviceIdentity, "name" | "version">,
): Promise<boolean> {
  const rows = await sql`
    UPDATE link_devices
    SET connected = true, connection_id = ${device.connectionId}, last_seen_at = now(),
        name = ${identity.name}, version = ${identity.version}
    WHERE ${stillPaired(sql, device)}
    RETURNING id
  `;
  return rows.length > 0;
}

/**
 * A ping or frame from a connection: the device is seen now if this connection
 * still holds it. "unpaired" when the device is no longer paired this way, and
 * "replaced" when a newer connection holds it; either way this one must close.
 */
export async function touchDevice(sql: SQL, device: DeviceConnection): Promise<"held" | "replaced" | "unpaired"> {
  const [row] = await sql`
    UPDATE link_devices
    SET last_seen_at = CASE WHEN connection_id = ${device.connectionId} THEN now() ELSE last_seen_at END
    WHERE ${stillPaired(sql, device)}
    RETURNING connection_id = ${device.connectionId} AS held
  `;
  if (!row) return "unpaired";
  return row.held === true ? "held" : "replaced";
}

/**
 * A connection closed: the device is disconnected unless a newer connection,
 * perhaps on another relay instance, holds it now.
 */
export async function disconnectDevice(sql: SQL, deviceId: string, connectionId: string): Promise<void> {
  await sql`
    UPDATE link_devices SET connected = false, connection_id = NULL
    WHERE id = ${deviceId} AND connection_id = ${connectionId}
  `;
}

/** Unpair a device: its token and connection stop working and its plans serve nothing. */
export async function revokeDevice(sql: SQL, userId: string, deviceId: string): Promise<boolean> {
  const rows = await sql`
    UPDATE link_devices SET revoked_at = now(), token_hash = NULL, connected = false, connection_id = NULL
    WHERE id = ${deviceId} AND user_id = ${userId} AND revoked_at IS NULL
    RETURNING id
  `;
  return rows.length > 0;
}

/** Parse a `plans` frame's list, keeping the device kinds; throws on a malformed frame. */
export function reportedPlans(value: unknown): ReportedPlan[] {
  if (!Array.isArray(value) || value.length > MAX_PLANS) throw new Error("plans must be a list of at most 64 plans.");
  return value.flatMap((item): ReportedPlan[] => {
    if (!isRecord(item)) throw new Error("A plan must be an object.");
    const plan = {
      id: text(item.id, "id"),
      provider: text(item.provider, "provider"),
      name: text(item.name, "name"),
      label: optionalText(item.label, "label"),
      account_email: optionalText(item.account_email, "account_email"),
      unavailable_until: optionalTime(item.unavailable_until, "unavailable_until"),
      usage: usage(item.usage),
      last_used_at: optionalTime(item.last_used_at, "last_used_at"),
    };
    // API keys and Cloud plans are hosted Dari's own; a computer reports neither.
    return isDevicePlanKind(plan.provider) ? [plan] : [];
  });
}

/**
 * The device's plans are now exactly these: each is stored (under the id it
 * already has), and every other plan of the device is marked deleted.
 */
export async function storeReportedPlans(sql: SQL, device: { id: string; userId: string }, plans: ReportedPlan[]): Promise<void> {
  await sql.begin(async (tx) => {
    for (const plan of plans) await upsertPlan(tx, device, plan);
    await tx`
      UPDATE link_device_plans SET deleted_at = now(), updated_at = now()
      WHERE device_id = ${device.id} AND deleted_at IS NULL
        AND NOT (local_id = ANY(${tx.array(plans.map((plan) => plan.id), "TEXT")}))
    `;
  });
}

/** Store one plan the device reported; its Link id. */
export async function upsertPlan(sql: SQL, device: { id: string; userId: string }, plan: ReportedPlan): Promise<string> {
  const [row] = await sql`
    INSERT INTO link_device_plans (
      id, device_id, user_id, local_id, provider, name, label, account_email, unavailable_until, usage, last_used_at
    ) VALUES (
      ${newId("ldp")}, ${device.id}, ${device.userId}, ${plan.id}, ${plan.provider}, ${plan.name}, ${plan.label},
      ${plan.account_email}, ${plan.unavailable_until}, ${JSON.stringify(plan.usage)}::jsonb, ${plan.last_used_at}
    )
    ON CONFLICT (device_id, local_id) DO UPDATE SET
      user_id = excluded.user_id, provider = excluded.provider, name = excluded.name, label = excluded.label,
      account_email = excluded.account_email, unavailable_until = excluded.unavailable_until, usage = excluded.usage,
      -- Connecting a plan reports none yet; keep what the computer last reported.
      last_used_at = COALESCE(excluded.last_used_at, link_device_plans.last_used_at), updated_at = now(), deleted_at = NULL
    RETURNING id
  `;
  return row.id;
}

/**
 * Name one of the user's computers; an empty name goes back to what the
 * computer calls itself. False for a computer that is not theirs.
 */
export async function renameDevice(sql: SQL, userId: string, deviceId: string, name: string): Promise<boolean> {
  const rows = await sql`
    UPDATE link_devices SET display_name = ${name === "" ? null : name}
    WHERE id = ${deviceId} AND user_id = ${userId} AND revoked_at IS NULL
    RETURNING id
  `;
  return rows.length > 0;
}

/** The user's paired computers, the one seen most recently first. */
export async function userDevices(sql: SQL, userId: string): Promise<LinkDevice[]> {
  return (await sql`
    SELECT d.id, ${sql.unsafe(DEVICE_NAME)} AS name, ${sql.unsafe(ONLINE)} AS online FROM link_devices d
    WHERE d.user_id = ${userId} AND d.revoked_at IS NULL
    ORDER BY d.last_seen_at DESC NULLS LAST, d.created_at DESC, d.id
  `).map((row: Record<string, any>) => ({ id: row.id, name: row.name, online: row.online }));
}

/** One of the user's paired computers, with whether it is online; null when they have none by that id. */
export async function userDevice(sql: SQL, userId: string, deviceId: string): Promise<LinkDevice | null> {
  return (await userDevices(sql, userId)).find((device) => device.id === deviceId) ?? null;
}

/** The user's device plans, as Link shows them, oldest first. */
export async function userDevicePlans(sql: SQL, userId: string): Promise<LinkSubscription[]> {
  return (await sql`
    ${sql.unsafe(PLAN_COLUMNS)}
    WHERE p.user_id = ${userId} AND p.deleted_at IS NULL AND d.revoked_at IS NULL
    ORDER BY p.updated_at, p.id
  `).map(planFrom);
}

/** The device plans with these ids, whoever's. */
export async function devicePlansWithIds(sql: SQL, ids: readonly string[]): Promise<LinkSubscription[]> {
  return (await sql`
    ${sql.unsafe(PLAN_COLUMNS)}
    WHERE p.id = ANY(${sql.array([...ids], "TEXT")}) AND p.deleted_at IS NULL AND d.revoked_at IS NULL
    ORDER BY p.updated_at, p.id
  `).map(planFrom);
}

/** One of the user's live device plans with where it lives; null when they have none by that id. */
export async function userDevicePlan(
  sql: SQL,
  userId: string,
  planId: string,
): Promise<{ deviceId: string; localId: string } | null> {
  const [row] = await sql`
    SELECT p.device_id, p.local_id FROM link_device_plans p JOIN link_devices d ON d.id = p.device_id
    WHERE p.id = ${planId} AND p.user_id = ${userId} AND p.deleted_at IS NULL AND d.revoked_at IS NULL
  `;
  return row ? { deviceId: row.device_id, localId: row.local_id } : null;
}

export async function deletePlan(sql: SQL, planId: string): Promise<void> {
  await sql`UPDATE link_device_plans SET deleted_at = now(), updated_at = now() WHERE id = ${planId}`;
}

/** The user's live device plans among `ids`, in the order of `ids`, with whether each computer is online. */
export async function grantedDevicePlans(sql: SQL, userId: string, ids: readonly string[]): Promise<GrantedDevicePlan[]> {
  if (ids.length === 0) return [];
  const rows: GrantedDevicePlan[] = (await sql`
    SELECT p.id, p.device_id, p.local_id, p.provider, p.label, p.account_email, ${sql.unsafe(DEVICE_NAME)} AS device_name,
      ${sql.unsafe(ONLINE)} AS online,
      CASE WHEN p.unavailable_until > now() THEN p.unavailable_until END AS unavailable_until
    FROM link_device_plans p JOIN link_devices d ON d.id = p.device_id
    WHERE p.user_id = ${userId} AND p.id = ANY(${sql.array([...ids], "TEXT")}) AND p.deleted_at IS NULL
      AND d.revoked_at IS NULL
  `).map((row: Record<string, any>): GrantedDevicePlan => ({
    id: row.id,
    deviceId: row.device_id,
    localId: row.local_id,
    provider: row.provider,
    label: row.label,
    accountEmail: row.account_email,
    deviceName: row.device_name,
    online: row.online,
    unavailableUntil: row.unavailable_until === null ? null : new Date(row.unavailable_until).toISOString(),
  }));
  return rows.sort((a, b) => ids.indexOf(a.id) - ids.indexOf(b.id));
}

// Device `d`'s name: the user's own for it, else what the computer calls itself.
const DEVICE_NAME = "COALESCE(d.display_name, d.name)";

// Whether device `d` is online.
const ONLINE = `(d.connected AND d.last_seen_at > now() - interval '${ONLINE_WINDOW_SECONDS} seconds')`;

const PLAN_COLUMNS = `
  SELECT p.id, p.provider, p.name, p.label, p.account_email, p.usage, p.last_used_at, d.id AS device_id,
    ${DEVICE_NAME} AS device_name,
    ${ONLINE} AS online,
    CASE WHEN p.unavailable_until > now()
      THEN replace(to_char(p.unavailable_until AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'), '.000000Z', 'Z')
    END AS unavailable_until
  FROM link_device_plans p JOIN link_devices d ON d.id = p.device_id`;

function planFrom(row: Record<string, any>): LinkSubscription {
  return {
    id: row.id,
    provider: row.provider,
    name: row.name,
    label: row.label,
    accountEmail: row.account_email,
    unavailableUntil: row.unavailable_until,
    usage: usageWindows(row.usage, Date.now()),
    lastUsedAt: isoOrNull(row.last_used_at),
    device: { id: row.device_id, name: row.device_name, online: row.online },
  };
}

/** The windows a device reported that have not reset, shortest first. */
export function usageWindows(reported: unknown, now: number): LinkUsageWindow[] {
  if (!Array.isArray(reported)) return [];
  return reported
    .filter(isRecord)
    .map((item) => ({
      ...(item.model_family === "fable" ? { modelFamily: "fable" as const } : {}),
      minutes: Number(item.minutes),
      utilization: Number(item.utilization),
      resetsAt: String(item.resets_at),
    }))
    .filter((window) => Date.parse(window.resetsAt) > now)
    .sort((a, b) => a.minutes - b.minutes || (a.modelFamily ?? "").localeCompare(b.modelFamily ?? ""));
}

function text(value: unknown, field: string): string {
  if (typeof value !== "string" || !value.trim() || value.length > MAX_TEXT) {
    throw new Error(`${field} must be a non-empty string of at most ${MAX_TEXT} characters.`);
  }
  return value;
}

function optionalText(value: unknown, field: string): string | null {
  return value === undefined || value === null ? null : text(value, field);
}

/** A stored time as ISO 8601; null for none. */
export function isoOrNull(value: Date | string | null): string | null {
  return value === null ? null : new Date(value).toISOString();
}

function optionalTime(value: unknown, field: string): string | null {
  if (value === undefined || value === null) return null;
  if (typeof value !== "string" || Number.isNaN(Date.parse(value))) throw new Error(`${field} must be an ISO 8601 time.`);
  return new Date(value).toISOString();
}

function usage(value: unknown): ReportedPlan["usage"] {
  if (value === undefined || value === null) return [];
  if (!Array.isArray(value) || value.length > MAX_WINDOWS) throw new Error("usage must be a list of at most 16 windows.");
  return value.map((item) => {
    if (!isRecord(item) || !Number.isFinite(item.minutes) || !Number.isFinite(item.utilization)) {
      throw new Error("A usage window needs minutes and utilization.");
    }
    return {
      ...(item.model_family === undefined || item.model_family === null ? {} : { model_family: text(item.model_family, "model_family") }),
      minutes: Number(item.minutes),
      utilization: Number(item.utilization),
      resets_at: optionalTime(item.resets_at, "resets_at") ?? (() => {
        throw new Error("A usage window needs resets_at.");
      })(),
    };
  });
}
