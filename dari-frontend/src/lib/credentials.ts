export const CREDENTIAL_NAME_PATTERN = /^[A-Z_][A-Z0-9_]*$/;

export function normalizedCredentialName(value: string): string {
  return value.trim();
}

export function validateCredentialName(value: string): string | null {
  const name = normalizedCredentialName(value);
  if (!name) return "Credential name is required.";
  if (!CREDENTIAL_NAME_PATTERN.test(name)) {
    return "Use an environment-variable name like OPENAI_API_KEY (A-Z, 0-9, underscores; cannot start with a number).";
  }
  return null;
}
