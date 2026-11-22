/** A prefixed row ID in the control plane's format: `usr_<32 hex>`, as `generate_prefixed_id`. */
export function newId(prefix: string): string {
  const normalized = prefix.trim().replace(/^_+|_+$/g, "");
  if (!normalized) throw new Error("Identifier prefix must be non-empty.");
  return `${normalized}_${crypto.randomUUID().replaceAll("-", "")}`;
}
