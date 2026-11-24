import type { SQL } from "bun";
import { isReasoningEffort, isRecord } from "@mupt-ai/dari-router/policy-engine";
import type {
  GatewayPlatform,
  PendingLeaseWrite,
  PrefixStateWrite,
  SessionPin,
  SessionPinKey,
} from "@mupt-ai/dari-gateway/platform/platform";

import type { RoutingDb } from "../db/client";

// Ported from the control plane's routing_logs.py / routing_session_pins.py;
// the clip limits and retention windows must stay equal to theirs.
const MODEL_NAME_MAX_CHARS = 240;
const REASON_MAX_CHARS = 2000;
const CONVERSATION_ID_MAX_CHARS = 64;
const REASONING_BUCKET_MAX_CHARS = 32;
const PENDING_LEASE_OUTPUT_TEXT_MAX_CHARS = 20_000;
const SESSION_PIN_KEY_MAX_CHARS = 64;
const SESSION_PIN_FIELD_MAX_CHARS = 200;
// Expired prefix rows and idle pins are swept on a random fraction of
// prefix writes; expired rows are already invisible to resolve.
const CLEANUP_PROBABILITY = 0.01;
const PREFIX_HASH = /^[0-9a-f]{64}$/;
// Python's AwareDatetime: an ISO timestamp that names its offset.
const AWARE_TIMESTAMP = /^\d{4}-\d\d-\d\dT[\d:.]+(Z|[+-]\d\d:?\d\d)$/i;

type RoutingState = Pick<GatewayPlatform, "writePrefixState" | "writePendingLease" | "readSessionPin" | "writeSessionPin">;

/** Prefix state and session pins, read and written straight to Postgres. */
export function routingStateFromDb(db: () => RoutingDb, random: () => number = Math.random): RoutingState {
  return {
    writePrefixState: async (write) => {
      await db().run((sql) => recordPrefixState(sql, write, random));
    },
    writePendingLease: async (write) => {
      await db().run((sql) => recordPendingLease(sql, write));
    },
    readSessionPin: (key) => db().run((sql) => lookupSessionPin(sql, key)),
    writeSessionPin: (write) => db().run((sql) => upsertSessionPin(sql, write)),
  };
}

/**
 * Apply one turn's prefix entry and touch ahead of its full report, in one
 * transaction. The full report re-applies the same state later; the
 * freshness guards make that a no-op, so both orders and duplicates are
 * safe. Returns false on a constraint violation instead of failing: the
 * full report is the fallback writer.
 */
export async function recordPrefixState(
  sql: SQL,
  write: PrefixStateWrite,
  random: () => number = Math.random,
): Promise<boolean> {
  if (write.prefix_entry === null && write.touched_prefix_hash === null) {
    throw new Error("prefix_entry or touched_prefix_hash is required.");
  }
  if (!AWARE_TIMESTAMP.test(write.received_at) || Number.isNaN(Date.parse(write.received_at))) {
    throw new Error("received_at must be a timestamp with an offset.");
  }
  if (write.touched_prefix_hash !== null) prefixHash(write.touched_prefix_hash);
  const entry = write.prefix_entry === null ? null : prefixEntryRow(write.prefix_entry);
  try {
    await sql.begin(async (tx) => {
      const routeZdr = await routeZdrInOrganization(tx, write.organization_id, write.router_id);
      if (entry !== null) {
        const row = write.zdr || routeZdr
          ? { ...entry, reason: null, pending_lease_reason: null, pending_lease_output_text: null }
          : entry;
        await upsertPrefixEntry(tx, write.router_id, write.received_at, row);
      }
      if (write.touched_prefix_hash !== null) {
        // Out-of-order writes must not move a fresher entry's clock backward.
        await tx`
          UPDATE routing_prefix_entries SET updated_at = ${write.received_at}::timestamptz
          WHERE prefix_hash = ${write.touched_prefix_hash}
            AND updated_at < ${write.received_at}::timestamptz
        `;
      }
      if (random() < CLEANUP_PROBABILITY) {
        await tx`DELETE FROM routing_prefix_entries WHERE updated_at < now() - interval '1 hour'`;
        await tx`DELETE FROM routing_session_pins WHERE updated_at < now() - interval '30 days'`;
      }
    });
  } catch (error) {
    if (isIntegrityError(error)) return false;
    throw error;
  }
  return true;
}

/**
 * Stamp or clear the conversation's prefetched lease on every recent row of
 * the conversation: the prefetch lands asynchronously, and the expiry turn's
 * resolve must find it on whichever row is deepest by then. Returns the
 * number of rows updated.
 */
export async function recordPendingLease(sql: SQL, write: PendingLeaseWrite): Promise<number> {
  if (!Number.isInteger(write.decided_at_depth) || write.decided_at_depth < 0) {
    throw new Error("decided_at_depth must be a non-negative integer.");
  }
  const lease = write.pending_lease;
  if (lease !== null && (!Number.isInteger(lease.turns) || lease.turns <= 0)) {
    throw new Error("pending_lease.turns must be a positive integer.");
  }
  // A Dari Link grant's conversation runs under the grant's id.
  const [route] = (await sql`
    SELECT
      coalesce((SELECT zdr FROM model_routers WHERE id = ${write.router_id}), false)
      OR coalesce((SELECT save_history FROM link_grants WHERE id = ${write.router_id}) IS false, false) AS zdr
  `) as Array<{ zdr: boolean }>;
  const zdr = route!.zdr;
  const depth = write.decided_at_depth;
  const result = await sql`
    UPDATE routing_prefix_entries SET
      pending_lease_model = ${lease?.model ?? null},
      pending_lease_reasoning_effort = ${lease?.reasoning_effort ?? null},
      pending_lease_turns = ${lease?.turns ?? null},
      pending_lease_reason = ${zdr ? null : lease?.reason ?? null},
      pending_lease_output_text = ${zdr ? null : clip(lease?.output_text ?? null, PENDING_LEASE_OUTPUT_TEXT_MAX_CHARS)},
      pending_lease_decided_at_depth = ${depth}
    WHERE router_id = ${write.router_id}
      AND conversation_id = ${write.conversation_id}
      AND updated_at > now() - interval '30 minutes'
      -- Generation fence: a write decided shallower than the last applied
      -- one is a stale prefetch.
      AND (pending_lease_decided_at_depth IS NULL OR pending_lease_decided_at_depth <= ${depth})
  `;
  return result.count;
}

/** The pin held under one pin key, or null. Serving it refreshes its retention at most daily. */
export async function lookupSessionPin(sql: SQL, key: SessionPinKey): Promise<SessionPin | null> {
  checkLength("router_id", key.routerId, 255);
  checkLength("pin_key", key.pinKey, SESSION_PIN_KEY_MAX_CHARS);
  const [pin] = (await sql`
    SELECT model, reasoning_effort FROM routing_session_pins
    WHERE router_id = ${key.routerId} AND pin_key = ${key.pinKey}
      AND updated_at >= now() - interval '30 days'
  `) as Array<{ model: string; reasoning_effort: string }>;
  if (pin === undefined) return null;
  await sql`
    UPDATE routing_session_pins SET updated_at = now()
    WHERE router_id = ${key.routerId} AND pin_key = ${key.pinKey}
      AND updated_at < now() - interval '1 day'
  `;
  if (!isReasoningEffort(pin.reasoning_effort)) {
    throw new Error("session-pin lookup returned a malformed pin");
  }
  return { model: pin.model, reasoningEffort: pin.reasoning_effort };
}

/** Set the pin held under one pin key; the last write wins. */
export async function upsertSessionPin(sql: SQL, write: SessionPinKey & SessionPin): Promise<void> {
  checkLength("router_id", write.routerId, 255);
  checkLength("pin_key", write.pinKey, SESSION_PIN_KEY_MAX_CHARS);
  checkLength("model", write.model, SESSION_PIN_FIELD_MAX_CHARS);
  checkLength("reasoning_effort", write.reasoningEffort, SESSION_PIN_FIELD_MAX_CHARS);
  const [router] = await sql`SELECT 1 FROM model_routers WHERE id = ${write.routerId}`;
  if (router === undefined) throw new Error(`Unknown router '${write.routerId}'.`);
  await sql`
    INSERT INTO routing_session_pins (router_id, pin_key, model, reasoning_effort, created_at, updated_at)
    VALUES (${write.routerId}, ${write.pinKey}, ${write.model}, ${write.reasoningEffort}, now(), now())
    ON CONFLICT (router_id, pin_key) DO UPDATE SET
      model = EXCLUDED.model,
      reasoning_effort = EXCLUDED.reasoning_effort,
      updated_at = EXCLUDED.updated_at
  `;
}

/**
 * Whether the write's router is ZDR; rejects an org/router pairing that is
 * wrong. A Dari Link grant's requests run under the grant's id. Soft-deleted
 * routers and revoked grants are accepted: a request served moments before
 * legitimately writes after.
 */
async function routeZdrInOrganization(sql: SQL, organizationId: string, routerId: string): Promise<boolean> {
  const [router] = (await sql`
    SELECT organization_id, zdr FROM model_routers WHERE id = ${routerId}
  `) as Array<{ organization_id: string; zdr: boolean }>;
  if (router !== undefined) {
    if (router.organization_id === organizationId) return router.zdr;
  } else {
    const [grant] = (await sql`
      SELECT organization_id, save_history FROM link_grants WHERE id = ${routerId}
    `) as Array<{ organization_id: string; save_history: boolean }>;
    if (grant !== undefined && grant.organization_id === organizationId) return !grant.save_history;
  }
  throw new Error("Router does not exist or does not belong to the organization.");
}

type PrefixEntryRow = ReturnType<typeof prefixEntryRow>;

function prefixEntryRow(entry: Record<string, unknown>) {
  const loose = optionalString(entry, "loose_prefix_hash");
  return {
    prefix_hash: prefixHash(entry.prefix_hash),
    loose_prefix_hash: loose === null ? null : prefixHash(loose),
    conversation_id: clip(requiredString(entry, "conversation_id"), CONVERSATION_ID_MAX_CHARS),
    model: clip(requiredString(entry, "model"), MODEL_NAME_MAX_CHARS),
    provider: clip(optionalString(entry, "provider"), MODEL_NAME_MAX_CHARS),
    next_model: clip(optionalString(entry, "next_model"), MODEL_NAME_MAX_CHARS),
    next_reasoning_effort: optionalString(entry, "next_reasoning_effort"),
    message_depth: requiredInt(entry, "message_depth"),
    lease_depth: requiredInt(entry, "lease_depth"),
    provider_block_depth: optionalInt(entry, "provider_block_depth"),
    prompt_anchor_depth: optionalInt(entry, "prompt_anchor_depth"),
    input_tokens: requiredInt(entry, "input_tokens"),
    cache_read_tokens: requiredInt(entry, "cache_read_tokens"),
    cache_write_tokens: requiredInt(entry, "cache_write_tokens"),
    prompt_tokens: requiredInt(entry, "prompt_tokens"),
    benchmark_replay_depth: optionalInt(entry, "benchmark_replay_depth"),
    tool_choice_fp: requiredString(entry, "tool_choice_fp"),
    response_format_fp: requiredString(entry, "response_format_fp"),
    reasoning_bucket: clip(optionalString(entry, "reasoning_bucket"), REASONING_BUCKET_MAX_CHARS),
    lease_turns_remaining: optionalInt(entry, "lease_turns_remaining"),
    pending_lease_model: optionalString(entry, "pending_lease_model"),
    pending_lease_reasoning_effort: optionalString(entry, "pending_lease_reasoning_effort"),
    pending_lease_turns: optionalInt(entry, "pending_lease_turns"),
    pending_lease_reason: optionalString(entry, "pending_lease_reason"),
    pending_lease_output_text: clip(
      optionalString(entry, "pending_lease_output_text"),
      PENDING_LEASE_OUTPUT_TEXT_MAX_CHARS,
    ),
    reason: clip(optionalString(entry, "reason"), REASON_MAX_CHARS),
  };
}

/**
 * One atomic upsert: the fast write and the full report apply the same entry
 * concurrently and in either order, and freshness (stamped with when the
 * request was received, since provider caches are read at its start) only
 * advances. Pending-lease state is owned by the pending-lease write, so a
 * re-application keeps it and never lowers the row's fence.
 */
async function upsertPrefixEntry(sql: SQL, routerId: string, receivedAt: string, e: PrefixEntryRow): Promise<void> {
  await sql`
    INSERT INTO routing_prefix_entries (
      prefix_hash, loose_prefix_hash, router_id, conversation_id, model, provider,
      next_model, next_reasoning_effort, message_depth, provider_block_depth,
      prompt_anchor_depth, input_tokens, cache_read_tokens, cache_write_tokens,
      prompt_tokens, benchmark_replay_depth, tool_choice_fp, response_format_fp,
      reasoning_bucket, lease_turns_remaining, pending_lease_model,
      pending_lease_reasoning_effort, pending_lease_turns, pending_lease_reason,
      pending_lease_output_text, pending_lease_decided_at_depth, reason, updated_at
    ) VALUES (
      ${e.prefix_hash}, ${e.loose_prefix_hash}, ${routerId}, ${e.conversation_id}, ${e.model}, ${e.provider},
      ${e.next_model}, ${e.next_reasoning_effort}, ${e.message_depth}, ${e.provider_block_depth},
      ${e.prompt_anchor_depth}, ${e.input_tokens}, ${e.cache_read_tokens}, ${e.cache_write_tokens},
      ${e.prompt_tokens}, ${e.benchmark_replay_depth}, ${e.tool_choice_fp}, ${e.response_format_fp},
      ${e.reasoning_bucket}, ${e.lease_turns_remaining}, ${e.pending_lease_model},
      ${e.pending_lease_reasoning_effort}, ${e.pending_lease_turns}, ${e.pending_lease_reason},
      ${e.pending_lease_output_text}, ${e.lease_depth}, ${e.reason}, ${receivedAt}::timestamptz
    )
    ON CONFLICT (prefix_hash) DO UPDATE SET
      loose_prefix_hash = EXCLUDED.loose_prefix_hash,
      router_id = EXCLUDED.router_id,
      conversation_id = EXCLUDED.conversation_id,
      model = EXCLUDED.model,
      provider = EXCLUDED.provider,
      next_model = EXCLUDED.next_model,
      next_reasoning_effort = EXCLUDED.next_reasoning_effort,
      message_depth = EXCLUDED.message_depth,
      provider_block_depth = EXCLUDED.provider_block_depth,
      prompt_anchor_depth = EXCLUDED.prompt_anchor_depth,
      input_tokens = EXCLUDED.input_tokens,
      cache_read_tokens = EXCLUDED.cache_read_tokens,
      cache_write_tokens = EXCLUDED.cache_write_tokens,
      prompt_tokens = EXCLUDED.prompt_tokens,
      benchmark_replay_depth = EXCLUDED.benchmark_replay_depth,
      tool_choice_fp = EXCLUDED.tool_choice_fp,
      response_format_fp = EXCLUDED.response_format_fp,
      reasoning_bucket = EXCLUDED.reasoning_bucket,
      lease_turns_remaining = EXCLUDED.lease_turns_remaining,
      reason = EXCLUDED.reason,
      updated_at = EXCLUDED.updated_at,
      pending_lease_decided_at_depth = greatest(
        coalesce(routing_prefix_entries.pending_lease_decided_at_depth, 0),
        EXCLUDED.pending_lease_decided_at_depth
      )
    WHERE routing_prefix_entries.updated_at < EXCLUDED.updated_at
  `;
}

// Python's clip_optional_string: stripped, empty is null, cut to the limit in code points.
function clip(value: string | null, maxChars: number): string | null {
  if (value === null) return null;
  const stripped = value.trim();
  return stripped ? Array.from(stripped).slice(0, maxChars).join("") : null;
}

function prefixHash(value: unknown): string {
  if (typeof value !== "string" || !PREFIX_HASH.test(value)) throw new Error("Malformed prefix hash.");
  return value;
}

function requiredString(entry: Record<string, unknown>, key: string): string {
  const value = entry[key];
  if (typeof value !== "string") throw new Error(`prefix_entry.${key} must be a string.`);
  return value;
}

function optionalString(entry: Record<string, unknown>, key: string): string | null {
  const value = entry[key] ?? null;
  return value === null ? null : requiredString(entry, key);
}

function requiredInt(entry: Record<string, unknown>, key: string): number {
  const value = entry[key];
  if (!Number.isInteger(value)) throw new Error(`prefix_entry.${key} must be an integer.`);
  return value as number;
}

function optionalInt(entry: Record<string, unknown>, key: string): number | null {
  return (entry[key] ?? null) === null ? null : requiredInt(entry, key);
}

function checkLength(name: string, value: string, max: number): void {
  if (value.length < 1 || value.length > max) throw new Error(`${name} must be 1 to ${max} characters.`);
}

// SQLSTATE class 23: not-null, foreign-key, unique, and check violations.
function isIntegrityError(error: unknown): boolean {
  return isRecord(error) && typeof error.errno === "string" && error.errno.startsWith("23");
}
