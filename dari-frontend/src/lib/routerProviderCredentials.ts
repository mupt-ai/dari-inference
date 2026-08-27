import type {
  AwsSigV4ProviderAuth,
  ProviderAuthSummary,
  ProviderKeySource,
  RouterModelGroup,
} from "./auth";
import { providerSupportsManagedKey } from "../routes/routerModels";

export type ProviderKeyMode = "managed" | "existing" | "new" | "aws_sigv4";
export type EditableProviderCredentialMode = Extract<
  ProviderKeyMode,
  "new" | "aws_sigv4"
>;

export const PROVIDER_KEY_MODE_OPTIONS: {
  value: ProviderKeyMode;
  label: string;
}[] = [
  { value: "managed", label: "Managed" },
  { value: "existing", label: "Saved Key" },
  { value: "new", label: "API Key" },
  { value: "aws_sigv4", label: "AWS IAM" },
];

type RouterCredentialSnapshot = {
  provider_key_sources: Record<string, ProviderKeySource>;
  provider_credential_ids: Record<string, string>;
  provider_auth?: Record<string, ProviderAuthSummary>;
};

export type AwsSigV4ProviderAuthDraft = AwsSigV4ProviderAuth;

export function emptyAwsSigV4ProviderAuth(
  region = "",
): AwsSigV4ProviderAuthDraft {
  return {
    type: "aws_sigv4",
    access_key_id: "",
    secret_access_key: "",
    session_token: "",
    region,
  };
}

function awsSigV4SecretFieldsChanged(
  draft: AwsSigV4ProviderAuthDraft | undefined,
): boolean {
  return Boolean(
    draft?.access_key_id.trim()
      || draft?.secret_access_key.trim()
      || draft?.session_token?.trim(),
  );
}

export function awsSigV4ProviderAuthChanged(
  draft: AwsSigV4ProviderAuthDraft | undefined,
  existing: ProviderAuthSummary | undefined,
): boolean {
  return (
    awsSigV4SecretFieldsChanged(draft)
    || (draft?.region.trim() ?? "") !== (existing?.region ?? "")
  );
}

export function awsSigV4ProviderAuthMissing(
  draft: AwsSigV4ProviderAuthDraft | undefined,
  existing: ProviderAuthSummary | undefined,
): boolean {
  if (
    existing?.type === "aws_sigv4"
    && !awsSigV4SecretFieldsChanged(draft)
  ) {
    return !draft?.region.trim();
  }
  return !(
    draft?.access_key_id.trim()
      && draft.secret_access_key.trim()
      && draft.region.trim()
  );
}

export function providerCredentialDraftError({
  mode,
  apiKey,
  awsAuth,
  hasStoredSecret,
}: {
  mode: EditableProviderCredentialMode;
  apiKey: string;
  awsAuth: AwsSigV4ProviderAuth;
  hasStoredSecret: boolean;
}): string | null {
  if (mode === "new") {
    return hasStoredSecret || apiKey.trim() ? null : "Enter an API key.";
  }

  const secretFieldsChanged = Boolean(
    awsAuth.access_key_id.trim()
      || awsAuth.secret_access_key.trim()
      || awsAuth.session_token?.trim(),
  );
  if (!awsAuth.region.trim()) {
    return "Enter the AWS region used for Bedrock requests.";
  }
  if (
    (!hasStoredSecret || secretFieldsChanged)
    && (!awsAuth.access_key_id.trim() || !awsAuth.secret_access_key.trim())
  ) {
    return "Enter both the access key ID and secret access key to replace AWS credentials.";
  }
  return null;
}

export function awsSigV4ProviderAuthUpdate(
  draft: AwsSigV4ProviderAuthDraft | undefined,
  existing?: ProviderAuthSummary,
): AwsSigV4ProviderAuth | null {
  const region = draft?.region.trim();
  if (!region) return null;
  if (
    existing?.type === "aws_sigv4"
    && !awsSigV4SecretFieldsChanged(draft)
  ) {
    if (region === existing.region) return null;
    return {
      type: "aws_sigv4",
      access_key_id: "",
      secret_access_key: "",
      region,
    };
  }
  if (!draft?.access_key_id.trim() || !draft.secret_access_key.trim()) {
    return null;
  }
  return {
    type: "aws_sigv4",
    access_key_id: draft.access_key_id.trim(),
    secret_access_key: draft.secret_access_key.trim(),
    ...(draft.session_token?.trim()
      ? { session_token: draft.session_token.trim() }
      : {}),
    region,
  };
}

export function initialProviderKeyMode(
  provider: string,
  router: RouterCredentialSnapshot | null,
  modelGroups: RouterModelGroup[] | null,
  models: string[]
): ProviderKeyMode {
  if (router?.provider_auth?.[provider]?.type === "aws_sigv4") return "aws_sigv4";
  if (router?.provider_credential_ids[provider]) return "existing";
  if (router?.provider_key_sources[provider] === "user") return "new";
  if (router?.provider_key_sources[provider] === "managed") return "managed";
  return providerSupportsManagedKey(provider, modelGroups, models)
    ? "managed"
    : "new";
}
