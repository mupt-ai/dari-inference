export function scrubSecrets(text: string, secrets: readonly string[] = []): string {
  let scrubbed = text.replace(/sk-[A-Za-z0-9+/_=-]{8,}/g, "sk-…");
  const uniqueSecrets = [...new Set(secrets.filter(Boolean))].sort(
    (left, right) => right.length - left.length,
  );
  for (const secret of uniqueSecrets) {
    scrubbed = scrubbed.replaceAll(secret, "…");
  }
  return scrubbed;
}

export function scrubSecretValues(
  value: unknown,
  secrets: readonly string[],
): unknown {
  if (typeof value === "string") return scrubSecrets(value, secrets);
  if (Array.isArray(value)) {
    return value.map((item) => scrubSecretValues(item, secrets));
  }
  if (typeof value !== "object" || value === null) return value;
  return Object.fromEntries(
    Object.entries(value).map(([key, item]) => [
      key,
      scrubSecretValues(item, secrets),
    ]),
  );
}
