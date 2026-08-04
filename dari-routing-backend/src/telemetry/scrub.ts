export function scrubSecrets(text: string): string {
  return text.replace(/sk-[A-Za-z0-9+/_=-]{8,}/g, "sk-…");
}
