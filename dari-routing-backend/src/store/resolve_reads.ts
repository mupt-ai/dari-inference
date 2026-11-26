import type { SQL } from "bun";
import { isoTimestamp } from "../db/client";

/**
 * The rows resolve reads: routers, API keys, Link grants, credentials, evals,
 * and the router model catalog.
 * Each takes one pooled connection's `sql`; none calls out of the database.
 */

/** A timestamptz as pydantic's JSON writes it: UTC with `Z`, microseconds only when not zero. */
function jsonTimestamp(column: string): string {
  return `replace(to_char(${column} AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'), '.000000Z', 'Z')`;
}

/** Postgres JSON as Bun returns it: already parsed, or text. */
export function parsedJson(value: unknown): unknown {
  return typeof value === "string" ? JSON.parse(value) : value;
}

export type RouterRow = {
  id: string;
  organization_id: string;
  provider_names: string[];
  routing_strategy: string;
  custom_config_json: unknown;
  role_models: unknown;
  role_prompts: unknown;
  model_thinking_levels: unknown;
  model_output_token_overrides: unknown;
  subscription_excluded_models: string[] | null;
  speculative_routing: boolean;
  session_pinning: boolean;
  native_compaction: boolean;
  primary_retries: number;
  eval_score_imputation: boolean;
  image_capability_filtering: boolean;
  allow_long_context: boolean;
  lease_context_enabled: boolean;
  selector_image_input_enabled: boolean;
  zdr: boolean;
};

const ROUTER_COLUMNS = `
  id, organization_id, provider_names, routing_strategy, custom_config_json, role_models, role_prompts,
  model_thinking_levels, model_output_token_overrides, subscription_excluded_models, speculative_routing,
  session_pinning, native_compaction, primary_retries, eval_score_imputation, image_capability_filtering,
  allow_long_context, lease_context_enabled, selector_image_input_enabled, zdr`;

function routerRow(raw: Record<string, unknown>): RouterRow {
  return {
    ...(raw as RouterRow),
    provider_names: (parsedJson(raw.provider_names) as string[] | null) ?? [],
    custom_config_json: parsedJson(raw.custom_config_json),
    role_models: parsedJson(raw.role_models),
    role_prompts: parsedJson(raw.role_prompts),
    model_thinking_levels: parsedJson(raw.model_thinking_levels),
    model_output_token_overrides: parsedJson(raw.model_output_token_overrides),
    subscription_excluded_models: parsedJson(raw.subscription_excluded_models) as string[] | null,
  };
}

export async function liveRouter(sql: SQL, routerId: string): Promise<RouterRow | null> {
  const [row] = (await sql.unsafe(
    `SELECT ${ROUTER_COLUMNS} FROM model_routers WHERE id = $1 AND deleted_at IS NULL`,
    [routerId],
  )) as Record<string, unknown>[];
  return row ? routerRow(row) : null;
}

export async function defaultRouter(sql: SQL, organizationId: string): Promise<RouterRow | null> {
  const [row] = (await sql.unsafe(
    `SELECT ${ROUTER_COLUMNS} FROM model_routers
     WHERE organization_id = $1 AND is_default IS true AND deleted_at IS NULL`,
    [organizationId],
  )) as Record<string, unknown>[];
  return row ? routerRow(row) : null;
}

export type LinkGrantRow = {
  id: string;
  user_id: string;
  organization_id: string;
  credential_ids: string[];
  save_history: boolean;
};

/** A Link grant resolve serves: unrevoked, its organization live with its user in it. */
export async function usableLinkGrant(sql: SQL, grantId: string): Promise<LinkGrantRow | null> {
  const [row] = (await sql`
    SELECT g.id, g.user_id, g.organization_id, g.credential_ids, g.save_history
    FROM link_grants g
    JOIN organizations o ON o.id = g.organization_id AND o.deleted_at IS NULL
    JOIN organization_memberships m ON m.organization_id = g.organization_id AND m.user_id = g.user_id
    WHERE g.id = ${grantId} AND g.revoked_at IS NULL
  `) as Record<string, unknown>[];
  if (!row) return null;
  return { ...(row as LinkGrantRow), credential_ids: (parsedJson(row.credential_ids) as string[] | null) ?? [] };
}

export type SecretRow = {
  id: string;
  name: string;
  credential_kind: string;
  provider: string | null;
  auth_scheme: string | null;
  oauth_provider: string | null;
  ciphertext: string;
  kms_key_name: string;
  deleted: boolean;
};

export type BindingRow = {
  provider: string;
  source: string;
  credential: SecretRow | null;
};

/** The router's credential bindings, each with its organization secret if any. */
export async function routerBindings(sql: SQL, routerId: string): Promise<BindingRow[]> {
  const rows = (await sql`
    SELECT b.provider, b.source,
      c.id, c.name, c.credential_kind, c.provider AS credential_provider, c.auth_scheme, c.oauth_provider,
      c.ciphertext, c.kms_key_name, c.deleted_at IS NOT NULL AS deleted
    FROM model_router_provider_credential_bindings b
    JOIN model_routers r ON r.id = b.router_id
    LEFT JOIN organization_credentials c ON c.id = b.credential_id
      AND c.scope = 'organization' AND c.organization_id = r.organization_id
    WHERE b.router_id = ${routerId}
    ORDER BY b.provider
  `) as Array<Record<string, any>>;
  return rows.map((row) => ({
    provider: row.provider,
    source: row.source,
    credential: row.id === null
      ? null
      : {
          id: row.id,
          name: row.name,
          credential_kind: row.credential_kind,
          provider: row.credential_provider,
          auth_scheme: row.auth_scheme,
          oauth_provider: row.oauth_provider,
          ciphertext: row.ciphertext,
          kms_key_name: row.kms_key_name,
          deleted: row.deleted,
        },
  }));
}

export type ModelSettingRow = { model_id: string; provider: string; fast_mode: boolean; api_fallback: boolean };

export async function modelSettings(sql: SQL, routerId: string): Promise<ModelSettingRow[]> {
  return (await sql`
    SELECT model_id, provider, fast_mode, subscription_api_fallback AS api_fallback
    FROM model_router_enabled_models
    WHERE router_id = ${routerId}
    ORDER BY row_index ASC, model_id ASC
  `) as ModelSettingRow[];
}

/** Providers whose bindings let the user's plans serve first. */
export async function subscriptionProviders(sql: SQL, routerId: string): Promise<string[]> {
  const rows = (await sql`
    SELECT provider FROM model_router_provider_credential_bindings
    WHERE router_id = ${routerId} AND subscription IS true
    ORDER BY provider
  `) as Array<{ provider: string }>;
  return rows.map((row) => row.provider);
}

/**
 * The plan kinds (`openai_codex`, ...) one of the user's connected gateways
 * reports and can serve now: reported within a day, as a live gateway does
 * hourly, and not at a usage limit.
 */
export async function gatewayPlanKinds(sql: SQL, userId: string, gatewayId: string): Promise<Set<string>> {
  const rows = (await sql`
    SELECT DISTINCT provider FROM local_subscriptions
    WHERE owner_user_id = ${userId} AND gateway_id = ${gatewayId}
      AND updated_at > now() - interval '1 day'
      AND (unavailable_until IS NULL OR unavailable_until <= now())
  `) as Array<{ provider: string }>;
  return new Set(rows.map((row) => row.provider));
}

export type LinkPlanRow = {
  id: string;
  credential_kind: string;
  oauth_provider: string | null;
  provider: string | null;
  ciphertext: string;
  kms_key_name: string;
  /** Python's `isoformat()` of the hold's end, or null. */
  unavailable_until: string | null;
};

/** The user's subscriptions and own API keys, in connection order. */
export async function userLinkPlans(sql: SQL, userId: string): Promise<LinkPlanRow[]> {
  return (await sql.unsafe(
    `SELECT id, credential_kind, oauth_provider, provider, ciphertext, kms_key_name,
       ${isoTimestamp("unavailable_until")} AS unavailable_until
     FROM organization_credentials
     WHERE owner_user_id = $1 AND scope = 'user' AND deleted_at IS NULL
     ORDER BY created_at ASC, id ASC`,
    [userId],
  )) as LinkPlanRow[];
}

/** An organization's live secret by id, or null. */
export async function organizationSecret(sql: SQL, organizationId: string, credentialId: string): Promise<SecretRow | null> {
  const [row] = (await sql`
    SELECT id, name, credential_kind, provider, auth_scheme, oauth_provider, ciphertext, kms_key_name, false AS deleted
    FROM organization_credentials
    WHERE scope = 'organization' AND organization_id = ${organizationId} AND id = ${credentialId} AND deleted_at IS NULL
  `) as SecretRow[];
  return row ?? null;
}

/** Stamp a credential's use at most every five minutes. */
export async function touchCredential(sql: SQL, credentialId: string): Promise<void> {
  await sql`
    UPDATE organization_credentials SET last_used_at = now()
    WHERE id = ${credentialId} AND (last_used_at IS NULL OR last_used_at < now() - interval '5 minutes')
  `;
}

export type EvalRow = { id: string; name: string; description: string | null; min_score: number; max_score: number };
export type EvalScoreRow = { eval_id: string; model_id: string; score: number; notes: string | null; metadata_json: unknown };

export async function organizationEvals(sql: SQL, organizationId: string): Promise<EvalRow[]> {
  return (await sql`
    SELECT id, name, description, min_score, max_score FROM evals
    WHERE organization_id = ${organizationId} AND deleted_at IS NULL
    ORDER BY created_at ASC, id ASC
  `) as EvalRow[];
}

/** Every score of these evals (of `modelIds` when given), in row order. */
export async function evalScores(sql: SQL, evalIds: string[], modelIds: readonly string[] | null): Promise<EvalScoreRow[]> {
  if (evalIds.length === 0 || (modelIds !== null && modelIds.length === 0)) return [];
  const rows = (modelIds === null
    ? await sql`
        SELECT eval_id, model_id, score, notes, metadata_json FROM eval_scores
        WHERE eval_id IN ${sql(evalIds)}
        ORDER BY eval_id ASC, row_index ASC, id ASC`
    : await sql`
        SELECT eval_id, model_id, score, notes, metadata_json FROM eval_scores
        WHERE eval_id IN ${sql(evalIds)} AND model_id IN ${sql([...modelIds])}
        ORDER BY eval_id ASC, row_index ASC, id ASC`) as EvalScoreRow[];
  return rows.map((row) => ({ ...row, metadata_json: parsedJson(row.metadata_json) }));
}

export type PublicEvalRow = EvalRow & { updated_at: string | null };

export async function publicEvals(sql: SQL): Promise<PublicEvalRow[]> {
  return (await sql.unsafe(
    `SELECT id, name, description, min_score, max_score, ${jsonTimestamp("updated_at")} AS updated_at
     FROM evals
     WHERE organization_id IS NULL AND deleted_at IS NULL AND id LIKE 'evl_public\\_%' ESCAPE '\\'
     ORDER BY id ASC`,
  )) as PublicEvalRow[];
}

export type PrefixEntryRow = {
  prefix_hash: string;
  loose_prefix_hash: string | null;
  conversation_id: string;
  model: string;
  provider: string | null;
  next_model: string | null;
  next_reasoning_effort: string | null;
  message_depth: number;
  provider_block_depth: number | null;
  prompt_anchor_depth: number | null;
  prompt_tokens: number;
  benchmark_replay_depth: number | null;
  input_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  tool_choice_fp: string;
  response_format_fp: string;
  reasoning_bucket: string | null;
  lease_turns_remaining: number | null;
  pending_lease_model: string | null;
  pending_lease_reasoning_effort: string | null;
  pending_lease_turns: number | null;
  pending_lease_reason: string | null;
  pending_lease_output_text: string | null;
  reason: string | null;
  updated_at: string;
};

// Resolve returns prefix entries up to this age (ROUTING_CONVERSATION_LOOKBACK).
const CONVERSATION_LOOKBACK = "30 minutes";
const PREFIX_SELECT = `
  SELECT prefix_hash, loose_prefix_hash, conversation_id, model, provider, next_model, next_reasoning_effort,
    message_depth, provider_block_depth, prompt_anchor_depth, prompt_tokens::float8 AS prompt_tokens,
    benchmark_replay_depth, input_tokens::float8 AS input_tokens, cache_read_tokens::float8 AS cache_read_tokens,
    cache_write_tokens::float8 AS cache_write_tokens, tool_choice_fp, response_format_fp, reasoning_bucket,
    lease_turns_remaining, pending_lease_model, pending_lease_reasoning_effort, pending_lease_turns,
    pending_lease_reason, pending_lease_output_text, reason, ${jsonTimestamp("updated_at")} AS updated_at
  FROM routing_prefix_entries
  WHERE router_id = $1 AND updated_at > now() - interval '${CONVERSATION_LOOKBACK}'`;
// The column, not the JSON-rendered `updated_at` alias, which sorts as text.
const PREFIX_ORDER = "ORDER BY routing_prefix_entries.updated_at DESC, message_depth DESC LIMIT $3";

/** Entries matching the lookup hashes on either tier, then the conversation's own. */
export async function prefixEntries(
  sql: SQL,
  routerId: string,
  prefixHashes: readonly string[] | null,
  conversationId: string | null,
  limit: number,
): Promise<PrefixEntryRow[]> {
  const entries: PrefixEntryRow[] = [];
  if (prefixHashes && prefixHashes.length > 0) {
    entries.push(...((await sql.unsafe(
      `${PREFIX_SELECT} AND (prefix_hash IN (SELECT jsonb_array_elements_text($2::jsonb)) OR loose_prefix_hash IN (SELECT jsonb_array_elements_text($2::jsonb))) ${PREFIX_ORDER}`,
      [routerId, JSON.stringify(prefixHashes), limit],
    )) as PrefixEntryRow[]));
  }
  if (conversationId) {
    entries.push(...((await sql.unsafe(
      `${PREFIX_SELECT} AND conversation_id = $2 ${PREFIX_ORDER}`,
      [routerId, conversationId, limit],
    )) as PrefixEntryRow[]));
  }
  return entries;
}

export type CatalogRecord = {
  id: string;
  organization_id: string | null;
  provider: string;
  provider_label: string | null;
  display_name: string;
  native_model_id: string | null;
  base_url: string | null;
  credential_id: string | null;
  api: string | null;
  context_window: number | null;
  supported_thinking_levels: unknown;
  supports_managed_key: boolean;
  input_cost_per_mtok: number;
  output_cost_per_mtok: number;
  cached_input_cost_per_mtok: number | null;
  cache_write_cost_per_mtok: number | null;
};

/** The built-in (`organizationId` null) or the organization's catalog rows for these model ids, by id. */
export async function selectCatalogRecords(
  sql: SQL,
  modelIds: readonly string[],
  organizationId: string | null,
): Promise<Map<string, CatalogRecord>> {
  if (modelIds.length === 0) return new Map();
  const rows = (organizationId === null
    ? await sql`SELECT * FROM routing_model_catalog_entries WHERE id IN ${sql(modelIds as string[])} AND organization_id IS NULL`
    : await sql`SELECT * FROM routing_model_catalog_entries WHERE id IN ${sql(modelIds as string[])} AND organization_id = ${organizationId}`) as CatalogRecord[];
  return new Map(rows.map((row) => [row.id, row]));
}
