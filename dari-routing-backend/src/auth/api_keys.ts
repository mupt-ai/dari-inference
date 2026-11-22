import type { SQL } from "bun";

export type ApiKeyType = "management" | "routing";

/** An accepted organization API key, as `AuthenticatedOrganizationApiKey`. */
export type AuthenticatedApiKey = {
  organizationId: string;
  apiKeyId: string;
  keyType: ApiKeyType;
  createdByUserId: string;
  createdForUserId: string | null;
  attributedToUserId: string | null;
  /** Who the key acts as: the user it was created for, else its creator. */
  userId: string;
  /** Only an explicitly trusted user may lend the key their credentials. */
  credentialUserId: string | null;
};

const API_KEY_TYPES = new Set<string>(["management", "routing"]);

/**
 * Port of `OrganizationService.authenticate_api_key`: the key whose SHA-256
 * hex digest is stored, unless it is revoked, expired, of another type, for
 * another organization, in a deleted organization, or acts as no user.
 * Null means the key is not accepted; the reason is not told.
 */
export async function authenticateApiKey(
  sql: SQL,
  plaintextKey: string,
  {
    requiredKeyType = "management",
    organizationId = null,
    touchLastUsed = true,
  }: { requiredKeyType?: ApiKeyType | null; organizationId?: string | null; touchLastUsed?: boolean } = {},
): Promise<AuthenticatedApiKey | null> {
  const keyHash = new Bun.CryptoHasher("sha256").update(plaintextKey, "utf8").digest("hex");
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
  `) as Array<{
    id: string;
    organization_id: string;
    key_type: string;
    created_by_user_id: string;
    created_for_user_id: string | null;
    attributed_to_user_id: string | null;
  }>;
  if (!row) return null;
  const keyType = row.key_type.trim().toLowerCase();
  if (!API_KEY_TYPES.has(keyType)) return null;
  if (requiredKeyType !== null && keyType !== requiredKeyType) return null;
  if (organizationId !== null && row.organization_id !== organizationId) return null;
  if (touchLastUsed) {
    // At most one write a minute per key, decided by the row itself so
    // concurrent requests do not each stamp it.
    await sql`
      UPDATE organization_api_keys SET last_used_at = now()
      WHERE id = ${row.id} AND (last_used_at IS NULL OR last_used_at < now() - interval '1 minute')
    `;
  }
  return {
    organizationId: row.organization_id,
    apiKeyId: row.id,
    keyType: keyType as ApiKeyType,
    createdByUserId: row.created_by_user_id,
    createdForUserId: row.created_for_user_id,
    attributedToUserId: row.attributed_to_user_id,
    userId: row.created_for_user_id ?? row.created_by_user_id,
    credentialUserId: row.created_for_user_id ?? row.attributed_to_user_id,
  };
}
