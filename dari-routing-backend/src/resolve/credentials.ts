import { endpointFromCredential, providerLabel, type ExecutionConfig } from "./catalog";

/**
 * Router provider credentials as resolve adapts them for the gateway: the
 * port of the control plane's `routing_credentials.py` read side.
 */

export type KeySource = "user" | "managed" | "subscription";

export type AwsSigV4 = {
  access_key_id: string;
  secret_access_key: string;
  session_token: string | null;
  region: string;
};
export type AwsAssumeRole = { role_arn: string; external_id: string; region: string };

export type StoredCredential = {
  source: KeySource;
  key: string | null;
  /** An organization secret still to be read and decrypted. */
  credential_id: string | null;
  aws_sigv4: AwsSigV4 | null;
  aws_assume_role: AwsAssumeRole | null;
  azure_endpoint: string | null;
  oauth_provider: string | null;
  /** The user's subscription row serving this provider. */
  subscription_credential_id: string | null;
};

/** A failure Python raises as `ValueError`; resolve answers it with a 503. */
export class ResolveConfigError extends Error {}

export function stored(source: KeySource, fields: Partial<StoredCredential> = {}): StoredCredential {
  return {
    source,
    key: null,
    credential_id: null,
    aws_sigv4: null,
    aws_assume_role: null,
    azure_endpoint: null,
    oauth_provider: null,
    subscription_credential_id: null,
    ...fields,
  };
}

export const AWS_AUTH_SCHEMES = new Set(["aws_sigv4", "aws_assume_role"]);
export const AZURE_API_KEY_SCHEME = "azure_api_key";
export const CHATGPT_BACKEND_URL = "https://chatgpt.com/backend-api";

const AWS_REGION = /^[a-z0-9]+(?:-[a-z0-9]+)+-[0-9]+$/;
const AWS_ROLE_ARN = /^arn:aws(?:-[a-z]+)?:iam::[0-9]{12}:role\/[\w+=,.@\/-]+$/;
const AZURE_ENDPOINT = /^https:\/\/[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?::[0-9]{1,5})?$/;

export function awsAuth(credential: StoredCredential): AwsSigV4 | AwsAssumeRole | null {
  return credential.aws_sigv4 ?? credential.aws_assume_role;
}

function decode(plaintext: string, message: string): unknown {
  try {
    return JSON.parse(plaintext);
  } catch {
    throw new ResolveConfigError(message);
  }
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function nonBlank(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

export function parseAwsSigV4(plaintext: string): AwsSigV4 {
  const value = decode(plaintext, "Stored AWS credential payload is invalid.");
  const label = "Amazon Bedrock";
  if (!isObject(value)) throw new ResolveConfigError(`Provider authentication for ${label} must be an object.`);
  if (value.type !== "aws_sigv4") throw new ResolveConfigError(`Provider authentication for ${label} has an unsupported type.`);
  const { access_key_id, secret_access_key, session_token, region } = value;
  if (!nonBlank(access_key_id)) throw new ResolveConfigError(`Provider authentication for ${label} requires an access key id.`);
  if (!nonBlank(secret_access_key)) throw new ResolveConfigError(`Provider authentication for ${label} requires a secret access key.`);
  if (session_token !== null && session_token !== undefined && !nonBlank(session_token)) {
    throw new ResolveConfigError(`Provider authentication for ${label} has an invalid session token.`);
  }
  if (typeof region !== "string" || !AWS_REGION.test(region.trim())) {
    throw new ResolveConfigError(`Provider authentication for ${label} has an invalid AWS region.`);
  }
  return {
    access_key_id: access_key_id.trim(),
    secret_access_key: secret_access_key.trim(),
    session_token: typeof session_token === "string" ? session_token.trim() : null,
    region: region.trim(),
  };
}

export function parseAwsAssumeRole(plaintext: string): AwsAssumeRole {
  const value = decode(plaintext, "Stored AWS credential payload is invalid.");
  if (!isObject(value) || value.type !== "aws_assume_role") {
    throw new ResolveConfigError("AWS AssumeRole credential payload is invalid.");
  }
  const { role_arn, external_id, region } = value;
  if (typeof role_arn !== "string" || !AWS_ROLE_ARN.test(role_arn.trim())) {
    throw new ResolveConfigError("AWS AssumeRole credential role ARN is invalid.");
  }
  if (!nonBlank(external_id)) throw new ResolveConfigError("AWS AssumeRole credential external ID is invalid.");
  if (typeof region !== "string" || !AWS_REGION.test(region.trim())) {
    throw new ResolveConfigError("AWS AssumeRole credential region is invalid.");
  }
  return { role_arn: role_arn.trim(), external_id: external_id.trim(), region: region.trim() };
}

export function azureCredential(plaintext: string, credentialId: string): StoredCredential {
  const value = decode(plaintext, "Stored Microsoft Azure credential payload is invalid.");
  if (!isObject(value) || value.type !== AZURE_API_KEY_SCHEME) {
    throw new ResolveConfigError("Microsoft Azure credential payload is invalid.");
  }
  const { api_key, endpoint } = value;
  if (!nonBlank(api_key)) throw new ResolveConfigError("Microsoft Azure credential API key is invalid.");
  const origin = typeof endpoint === "string" ? endpoint.trim().replace(/\/+$/, "") : "";
  if (!AZURE_ENDPOINT.test(origin)) {
    throw new ResolveConfigError(
      "Microsoft Azure credential endpoint must be the resource origin, "
        + "for example https://my-resource.services.ai.azure.com.",
    );
  }
  return stored("user", { key: api_key.trim(), credential_id: credentialId, azure_endpoint: origin });
}

/** An organization secret, decrypted, as the provider credential it holds. */
export function organizationProviderCredential(
  secret: { name: string; value: string; auth_scheme: string | null; oauth_provider: string | null },
  credentialId: string,
): StoredCredential {
  const value = secret.value.trim();
  if (!value) throw new ResolveConfigError(`Credential ${secret.name} is empty.`);
  if (secret.auth_scheme === "aws_sigv4") {
    return stored("user", { credential_id: credentialId, aws_sigv4: parseAwsSigV4(value) });
  }
  if (secret.auth_scheme === "aws_assume_role") {
    return stored("user", { credential_id: credentialId, aws_assume_role: parseAwsAssumeRole(value) });
  }
  if (secret.auth_scheme === AZURE_API_KEY_SCHEME) return azureCredential(value, credentialId);
  return stored("user", { key: value, credential_id: credentialId, oauth_provider: secret.oauth_provider });
}

export function validateCredentialProvider(
  provider: string,
  credential: { name: string; credential_kind: string; provider: string | null; auth_scheme: string | null },
  allowCustomBedrock = false,
): void {
  const incompatible = () =>
    new ResolveConfigError(`Credential ${credential.name} is not compatible with ${providerLabel(provider)}.`);
  const customBedrock = allowCustomBedrock
    && credential.provider === "amazon-bedrock"
    && AWS_AUTH_SCHEMES.has(credential.auth_scheme ?? "");
  if (credential.credential_kind !== "secret") throw incompatible();
  if (credential.provider !== null && credential.provider !== provider && !customBedrock) throw incompatible();
  if (AWS_AUTH_SCHEMES.has(credential.auth_scheme ?? "") && provider !== "amazon-bedrock" && !customBedrock) {
    throw incompatible();
  }
  if ((credential.auth_scheme === AZURE_API_KEY_SCHEME) !== endpointFromCredential(provider)) throw incompatible();
}

export function customProviderCredentialIds(configs: Record<string, ExecutionConfig>): Map<string, string> {
  const ids = new Map<string, string>();
  for (const config of Object.values(configs)) {
    if (config.credential_id === null) continue;
    const existing = ids.get(config.provider);
    if (existing !== undefined && existing !== config.credential_id) {
      throw new ResolveConfigError(`Custom provider ${providerLabel(config.provider)} has multiple credentials.`);
    }
    ids.set(config.provider, config.credential_id);
  }
  return ids;
}

/** Exactly `providers`, sorted, each of which must have a credential. */
export function credentialsForProviders(
  credentials: Map<string, StoredCredential>,
  providers: Iterable<string>,
): Map<string, StoredCredential> {
  const required = [...new Set(providers)].sort();
  const missing = required.filter((provider) => !credentials.has(provider));
  if (missing.length > 0) {
    throw new ResolveConfigError(`Stored router provider credentials for ${providerLabel(missing[0]!)} are missing.`);
  }
  return new Map(required.map((provider) => [provider, credentials.get(provider)!]));
}

export function validateManagedKeySources(
  credentials: Map<string, StoredCredential>,
  configs: Record<string, ExecutionConfig>,
): void {
  const support = new Map<string, boolean>();
  for (const config of Object.values(configs)) {
    support.set(config.provider, (support.get(config.provider) ?? true) && Boolean(config.supports_managed_key));
  }
  for (const [provider, credential] of credentials) {
    if (credential.source === "managed" && !(support.get(provider) ?? false)) {
      throw new ResolveConfigError(
        `Dari-managed ${providerLabel(provider)} provider keys are not available for one or more enabled models.`,
      );
    }
  }
}

export function modelConfigForOauth(
  config: ExecutionConfig,
  oauthProviders: Map<string, string>,
  codexBackendUrl: string,
): ExecutionConfig {
  const oauth = oauthProviders.get(config.provider);
  if (config.provider === "openai" && oauth === "openai_codex") {
    return {
      ...config,
      provider: "openai-codex",
      api: "openai-codex-responses",
      base_url: codexBackendUrl,
      supports_fast_mode: false,
      fast_mode_cost: null,
    };
  }
  if (config.provider === "anthropic" && oauth === "anthropic_claude_code") {
    return { ...config, supports_fast_mode: false, fast_mode_cost: null };
  }
  return config;
}

export function modelConfigsForCredentials(
  configs: Record<string, ExecutionConfig>,
  credentials: Map<string, StoredCredential>,
  codexBackendUrl: string,
): Record<string, ExecutionConfig> {
  const oauth = new Map<string, string>();
  const aws = new Set<string>();
  const azure = new Map<string, string>();
  for (const [provider, credential] of credentials) {
    if (credential.oauth_provider !== null) oauth.set(provider, credential.oauth_provider);
    if (awsAuth(credential) !== null) aws.add(provider);
    if (credential.azure_endpoint !== null) azure.set(provider, credential.azure_endpoint);
  }
  if (oauth.size === 0 && aws.size === 0 && azure.size === 0) return configs;
  return Object.fromEntries(
    Object.entries(configs).map(([model, config]) => {
      if (aws.has(config.provider)) return [model, { ...config, api: "bedrock-converse-stream" }];
      const endpoint = azure.get(config.provider);
      if (endpoint !== undefined) {
        const path = config.api === "anthropic-messages" ? "anthropic" : "openai/v1";
        return [model, { ...config, base_url: `${endpoint}/${path}` }];
      }
      return [model, modelConfigForOauth(config, oauth, codexBackendUrl)];
    }),
  );
}

// Dari-managed key slots (`managed_llm.py`), read from the routing service's
// environment under a DARI_MANAGED_ prefix: the provider library reads the
// bare names as an ambient fallback, which must never reach a request.
const MANAGED_KEY_ENV: Record<string, string> = {
  openai: "DARI_MANAGED_OPENAI_API_KEY",
  anthropic: "DARI_MANAGED_ANTHROPIC_API_KEY",
  fireworks: "DARI_MANAGED_FIREWORKS_API_KEY",
  meta: "DARI_MANAGED_META_AI_API_KEY",
  xai: "DARI_MANAGED_XAI_API_KEY",
};

export function managedProviderKey(provider: string, env: Record<string, string | undefined>): string | null {
  const name = MANAGED_KEY_ENV[provider.trim().toLowerCase()];
  const value = name === undefined ? undefined : env[name]?.trim();
  return value ? value : null;
}

export function providerKeys(
  credentials: Map<string, StoredCredential>,
  env: Record<string, string | undefined>,
): Record<string, string> {
  const keys: Record<string, string> = {};
  for (const [provider, credential] of credentials) {
    if (awsAuth(credential) !== null) continue;
    if (credential.source !== "managed") {
      if (credential.key === null) {
        throw new ResolveConfigError(`Stored router provider key for ${providerLabel(provider)} is missing.`);
      }
      keys[provider] = credential.key;
      continue;
    }
    const managed = managedProviderKey(provider, env);
    if (managed === null) {
      throw new ResolveConfigError(`Dari-managed ${providerLabel(provider)} provider key is not configured.`);
    }
    keys[provider] = managed;
  }
  return keys;
}

export function providerAuth(credentials: Map<string, StoredCredential>): Record<string, Record<string, string | null>> {
  const auth: Record<string, Record<string, string | null>> = {};
  for (const [provider, credential] of credentials) {
    if (credential.aws_sigv4 !== null) {
      auth[provider] = { type: "aws_sigv4", ...credential.aws_sigv4 };
    } else if (credential.aws_assume_role !== null) {
      auth[provider] = { type: "aws_assume_role", ...credential.aws_assume_role };
    }
  }
  return auth;
}

export function providerKeySources(credentials: Map<string, StoredCredential>): Record<string, KeySource> {
  return Object.fromEntries([...credentials.keys()].sort().map((provider) => [provider, credentials.get(provider)!.source]));
}
