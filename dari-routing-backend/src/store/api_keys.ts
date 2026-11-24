import type { SQL } from "bun";

/** A live organization API key row: not revoked, not expired, in a live organization, acting as an existing user. */
export type ApiKeyRow = {
  id: string;
  organization_id: string;
  key_type: string;
  created_by_user_id: string;
  created_for_user_id: string | null;
  attributed_to_user_id: string | null;
};

/** The live key whose SHA-256 hex digest is `keyHash`, if any. */
export async function findApiKeyByHash(sql: SQL, keyHash: string): Promise<ApiKeyRow | null> {
  const [row] = (await sql`
    SELECT
      k.id,
      k.organization_id,
      k.key_type,
      k.created_by_user_id,
      k.created_for_user_id,
      k.attributed_to_user_id
    FROM organization_api_keys k
    JOIN organizations o ON o.id = k.organization_id AND o.deleted_at IS NULL
    JOIN users u ON u.id = coalesce(k.created_for_user_id, k.created_by_user_id)
    WHERE k.key_hash = ${keyHash}
      AND k.revoked_at IS NULL
      AND (k.expires_at IS NULL OR k.expires_at > now())
  `) as ApiKeyRow[];
  return row ?? null;
}

/**
 * Stamps the key's last use, at most one write a minute per key, decided by
 * the row itself so concurrent requests do not each stamp it.
 */
export async function touchApiKeyLastUsed(sql: SQL, apiKeyId: string): Promise<void> {
  await sql`
    UPDATE organization_api_keys SET last_used_at = now()
    WHERE id = ${apiKeyId} AND (last_used_at IS NULL OR last_used_at < now() - interval '1 minute')
  `;
}
