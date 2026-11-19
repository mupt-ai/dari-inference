import { useMemo, useState, type FormEvent, type ReactNode } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { Check, Copy, Pencil, Plus, Trash2, X } from "lucide-react";

import { HelpTooltip } from "@/components/EvalFormSections";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import {
  DIALOG_CONTENT_CLASS,
  DIALOG_OVERLAY_CLASS,
} from "@/components/ui/dialog-classes";
import { DropdownSelect } from "@/components/ui/dropdown-select";
import { Input } from "@/components/ui/input";
import {
  createProviderCredential,
  deleteProviderCredential,
  updateProviderCredential,
  type AwsAssumeRoleTrust,
  type OrganizationCredential,
  type ProviderCredentialAuth,
  type RouterModelGroup,
} from "@/lib/auth";
import {
  cn,
  copyTextToClipboard,
  errorMessage,
  formatDateTime,
} from "@/lib/utils";

export type ProviderOption = { value: string; label: string };

type ProviderAuthScheme =
  | "api_key"
  | "aws_sigv4"
  | "aws_assume_role"
  | "azure_api_key";

const CUSTOM_PROVIDER_VALUE = "__custom__";

const AUTH_SCHEME_LABELS: Record<ProviderAuthScheme, string> = {
  api_key: "API Key",
  aws_sigv4: "AWS IAM",
  aws_assume_role: "AWS Role",
  azure_api_key: "API Key",
};

function isProviderAuthScheme(value: string | null): value is ProviderAuthScheme {
  return (
    value === "api_key" ||
    value === "aws_sigv4" ||
    value === "aws_assume_role" ||
    value === "azure_api_key"
  );
}

// Microsoft Azure keys only work together with the resource endpoint, so the
// provider fixes the scheme; Amazon Bedrock offers a choice; the rest use keys.
function defaultAuthScheme(provider: string): ProviderAuthScheme {
  return provider === "azure" ? "azure_api_key" : "api_key";
}

export function assumeRoleTrustPolicy(trust: AwsAssumeRoleTrust): string {
  return JSON.stringify(
    {
      Version: "2012-10-17",
      Statement: [
        {
          Effect: "Allow",
          Principal: { AWS: trust.principal_arn },
          Action: "sts:AssumeRole",
          Condition: { StringEquals: { "sts:ExternalId": trust.external_id } },
        },
      ],
    },
    null,
    2,
  );
}

const FALLBACK_PROVIDERS: ProviderOption[] = [
  { value: "openrouter", label: "OpenRouter" },
  { value: "vercel-ai-gateway", label: "Vercel AI Gateway" },
  { value: "amazon-bedrock", label: "Amazon Bedrock" },
  { value: "azure", label: "Microsoft Azure" },
  { value: "openai", label: "OpenAI" },
  { value: "anthropic", label: "Anthropic" },
  { value: "xai", label: "xAI" },
  { value: "fireworks", label: "Fireworks" },
  { value: "meta", label: "Meta" },
  { value: "google", label: "Google" },
];

export function providerOptions(
  groups: RouterModelGroup[] | null,
  credentials: OrganizationCredential[],
): ProviderOption[] {
  const labels = new Map(FALLBACK_PROVIDERS.map((item) => [item.value, item.label]));
  for (const group of groups ?? []) labels.set(group.provider, group.provider_label);
  for (const credential of credentials) {
    if (credential.provider && !labels.has(credential.provider)) {
      labels.set(credential.provider, humanizeProvider(credential.provider));
    }
  }
  return [...labels].map(([value, label]) => ({ value, label }));
}

export function ProviderCredentials({
  organizationId,
  credentials,
  modelGroups,
  awsAssumeRole,
  disabled,
  onChanged,
}: {
  organizationId: string;
  credentials: OrganizationCredential[];
  modelGroups: RouterModelGroup[] | null;
  awsAssumeRole: AwsAssumeRoleTrust | null;
  disabled: boolean;
  onChanged: (credential: OrganizationCredential, deleted?: boolean) => void;
}) {
  const options = useMemo(
    () => providerOptions(modelGroups, credentials),
    [credentials, modelGroups],
  );
  const typed = credentials.filter(
    (credential) =>
      credential.credential_scope === "organization" &&
      credential.credential_kind === "secret" &&
      credential.provider !== null &&
      isProviderAuthScheme(credential.auth_scheme),
  ).sort((a, b) => {
    const providerComparison = providerLabel(a.provider, options).localeCompare(
      providerLabel(b.provider, options),
    );
    return (
      providerComparison || credentialLabel(a).localeCompare(credentialLabel(b))
    );
  });
  const [dialog, setDialog] = useState<{
    provider: string;
    credential: OrganizationCredential | null;
  } | null>(null);
  const [pendingRemove, setPendingRemove] =
    useState<OrganizationCredential | null>(null);
  const [removing, setRemoving] = useState(false);
  const [removeError, setRemoveError] = useState<string | null>(null);

  async function removeCredential() {
    if (!pendingRemove) return;
    setRemoving(true);
    setRemoveError(null);
    try {
      const deleted = await deleteProviderCredential(
        organizationId,
        pendingRemove.id,
      );
      onChanged(deleted, true);
      setPendingRemove(null);
    } catch (error) {
      setRemoveError(errorMessage(error));
    } finally {
      setRemoving(false);
    }
  }

  return (
    <>
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-base font-medium">Saved Provider Credentials</h2>
        <Button
          type="button"
          variant="outline"
          size="sm"
          // Matches the subscription Add buttons; as tall as the heading.
          className="h-6 px-2 text-xs"
          disabled={disabled}
          onClick={() =>
            setDialog({ provider: options[0]?.value ?? "openrouter", credential: null })
          }
        >
          <Plus className="mr-1 size-3" aria-hidden="true" />
          Add Credential
        </Button>
      </div>

      {typed.length === 0 ? (
        <div className="border border-border bg-muted/20 p-4 text-sm text-muted-foreground">
          No provider credentials saved yet.
        </div>
      ) : (
        <div className="overflow-x-auto border border-border bg-card">
          <table className="w-full min-w-[760px] table-fixed">
            <thead>
              <tr className="border-b border-border text-left text-xs text-faint">
                <th className="w-[25%] px-3 py-2 font-normal">Name</th>
                <th className="w-[20%] px-3 py-2 font-normal">Provider</th>
                <th className="w-[18%] px-3 py-2 font-normal">Method</th>
                <th className="w-[14%] px-3 py-2 font-normal">Last Used</th>
                <th className="w-[15%] px-3 py-2 font-normal">Updated</th>
                <th className="w-32 px-3 py-2 font-normal">
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {typed.map((credential) => (
                <tr
                  key={credential.id}
                  className="transition-colors hover:bg-muted/30"
                >
                  <td className="px-3 py-2.5 text-xs font-medium text-foreground">
                    <span className="block truncate">
                      {credentialLabel(credential)}
                    </span>
                  </td>
                  <td className="px-3 py-2.5 text-xs text-muted-foreground">
                    <span className="block truncate">
                      {providerLabel(credential.provider, options)}
                    </span>
                  </td>
                  <td className="px-3 py-2.5">
                    <span className="block text-xs text-foreground">
                      {isProviderAuthScheme(credential.auth_scheme)
                        ? AUTH_SCHEME_LABELS[credential.auth_scheme]
                        : "API Key"}
                    </span>
                    {credential.auth_scheme === "aws_sigv4" ||
                    credential.auth_scheme === "aws_assume_role" ? (
                      <span className="mt-0.5 block truncate text-xs text-muted-foreground">
                        {credential.safe_metadata.region ?? "Region Unknown"}
                        {credential.safe_metadata.role_arn
                          ? ` · ${credential.safe_metadata.role_arn}`
                          : ""}
                      </span>
                    ) : null}
                  </td>
                  <td className="px-3 py-2.5 text-xs text-muted-foreground">
                    {credential.last_used_at
                      ? formatDateTime(credential.last_used_at)
                      : "Never"}
                  </td>
                  <td className="px-3 py-2.5 text-xs text-muted-foreground">
                    {formatDateTime(credential.updated_at)}
                  </td>
                  <td className="px-3 py-2.5">
                    <div className="flex items-center justify-end gap-1">
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        className="size-7"
                        aria-label={`Edit ${credentialLabel(credential)}`}
                        disabled={disabled}
                        onClick={() =>
                          setDialog({
                            provider:
                              credential.provider ??
                              options[0]?.value ??
                              "openrouter",
                            credential,
                          })
                        }
                      >
                        <Pencil className="size-3.5" aria-hidden="true" />
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        className="size-7"
                        aria-label={`Delete ${credentialLabel(credential)}`}
                        disabled={disabled}
                        onClick={() => {
                          setRemoveError(null);
                          setPendingRemove(credential);
                        }}
                      >
                        <Trash2 className="size-3.5" aria-hidden="true" />
                      </Button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {dialog ? (
        <ProviderCredentialDialog
          key={dialog.credential?.id ?? `new-${dialog.provider}`}
          organizationId={organizationId}
          provider={dialog.provider}
          providerName={
            options.find((option) => option.value === dialog.provider)?.label ??
            dialog.provider
          }
          providerOptions={options}
          credential={dialog.credential}
          awsAssumeRole={awsAssumeRole}
          disabled={disabled}
          onSaved={(credential) => {
            onChanged(credential);
            setDialog(null);
          }}
          onOpenChange={(open) => {
            if (!open) setDialog(null);
          }}
        />
      ) : null}

      <ConfirmDialog
        open={pendingRemove !== null}
        onOpenChange={(open) => {
          if (!open && !removing) {
            setPendingRemove(null);
            setRemoveError(null);
          }
        }}
        title={`Delete ${pendingRemove ? credentialLabel(pendingRemove) : "Credential"}?`}
        description="Routers and custom models must stop using this credential before it can be deleted."
        confirmLabel="Delete"
        cancelLabel="Cancel"
        variant="destructive"
        confirming={removing}
        onConfirm={removeCredential}
        error={removeError}
      />
    </>
  );
}

function ProviderCredentialDialog({
  organizationId,
  provider,
  providerName,
  providerOptions,
  credential,
  awsAssumeRole,
  disabled,
  onSaved,
  onOpenChange,
}: {
  organizationId: string;
  provider: string;
  providerName: string;
  providerOptions: ProviderOption[];
  credential: OrganizationCredential | null;
  awsAssumeRole: AwsAssumeRoleTrust | null;
  disabled: boolean;
  onSaved: (credential: OrganizationCredential) => void;
  onOpenChange: (open: boolean) => void;
}) {
  const editing = credential !== null;
  const [selectedProvider, setSelectedProvider] = useState(provider);
  const [customProviderSlug, setCustomProviderSlug] = useState("");
  const [label, setLabel] = useState(credentialLabel(credential));
  const storedAuthScheme = credential?.auth_scheme ?? null;
  const [authScheme, setAuthScheme] = useState<ProviderAuthScheme>(
    isProviderAuthScheme(storedAuthScheme)
      ? storedAuthScheme
      : defaultAuthScheme(provider),
  );
  const [apiKey, setApiKey] = useState("");
  const [endpoint, setEndpoint] = useState(
    credential?.safe_metadata.endpoint ?? "",
  );
  const [accessKeyId, setAccessKeyId] = useState("");
  const [secretAccessKey, setSecretAccessKey] = useState("");
  const [sessionToken, setSessionToken] = useState("");
  const [roleArn, setRoleArn] = useState(credential?.safe_metadata.role_arn ?? "");
  const [region, setRegion] = useState(credential?.safe_metadata.region ?? "");
  const authSchemeOptions: ProviderAuthScheme[] = [
    "api_key",
    "aws_sigv4",
    ...(awsAssumeRole ? (["aws_assume_role"] as const) : []),
  ];
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const customProvider = selectedProvider === CUSTOM_PROVIDER_VALUE;
  const effectiveProvider = customProvider
    ? customProviderSlug.trim().toLowerCase()
    : selectedProvider;
  const effectiveProviderName = customProvider
    ? customProviderSlug.trim() || "Custom Provider"
    : providerOptions.find((option) => option.value === selectedProvider)?.label ??
      providerName;

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const normalizedLabel = label.trim();
    if (!normalizedLabel) {
      setFormError("Enter a credential name.");
      return;
    }
    const normalizedProvider = effectiveProvider.trim().toLowerCase();
    if (!normalizedProvider) {
      setFormError("Enter a provider slug.");
      return;
    }
    let auth: ProviderCredentialAuth | undefined;
    let regionUpdate: string | undefined;
    let endpointUpdate: string | undefined;
    if (authScheme === "api_key") {
      if (!editing && !apiKey.trim()) {
        setFormError("Enter an API key.");
        return;
      }
      if (apiKey.trim()) {
        auth = { type: "api_key", api_key: apiKey.trim() };
      }
    } else if (authScheme === "azure_api_key") {
      const normalizedEndpoint = endpoint.trim().replace(/\/+$/, "");
      if (!normalizedEndpoint) {
        setFormError("Enter the Azure resource endpoint.");
        return;
      }
      if (!editing && !apiKey.trim()) {
        setFormError("Enter the Azure API key.");
        return;
      }
      if (apiKey.trim()) {
        auth = {
          type: "azure_api_key",
          api_key: apiKey.trim(),
          endpoint: normalizedEndpoint,
        };
      } else {
        endpointUpdate = normalizedEndpoint;
      }
    } else if (authScheme === "aws_assume_role") {
      const normalizedRegion = region.trim();
      const normalizedRoleArn = roleArn.trim();
      if (!normalizedRoleArn) {
        setFormError("Enter the IAM role ARN Dari should assume.");
        return;
      }
      if (!normalizedRegion) {
        setFormError("Enter the AWS region used for Bedrock requests.");
        return;
      }
      auth = {
        type: "aws_assume_role",
        role_arn: normalizedRoleArn,
        region: normalizedRegion,
      };
    } else {
      const normalizedRegion = region.trim();
      if (!normalizedRegion) {
        setFormError("Enter the AWS region used for Bedrock requests.");
        return;
      }
      const replacingAwsCredentials = Boolean(
        accessKeyId.trim() || secretAccessKey.trim() || sessionToken.trim(),
      );
      if (
        (!editing || replacingAwsCredentials) &&
        (!accessKeyId.trim() || !secretAccessKey.trim())
      ) {
        setFormError("Enter both the access key ID and secret access key.");
        return;
      }
      if (!editing || replacingAwsCredentials) {
        auth = {
          type: "aws_sigv4",
          access_key_id: accessKeyId.trim(),
          secret_access_key: secretAccessKey.trim(),
          ...(sessionToken.trim() ? { session_token: sessionToken.trim() } : {}),
          region: normalizedRegion,
        };
      } else {
        regionUpdate = normalizedRegion;
      }
    }
    setSaving(true);
    setFormError(null);
    try {
      let saved: OrganizationCredential;
      if (editing) {
        saved = await updateProviderCredential(organizationId, credential.id, {
          label: normalizedLabel,
          ...(auth ? { auth } : {}),
          ...(regionUpdate ? { region: regionUpdate } : {}),
          ...(endpointUpdate ? { endpoint: endpointUpdate } : {}),
        });
      } else {
        if (auth === undefined) {
          setFormError("Enter the provider credential.");
          return;
        }
        saved = await createProviderCredential(organizationId, {
          label: normalizedLabel,
          provider: normalizedProvider,
          auth,
        });
      }
      onSaved(saved);
    } catch (error) {
      setFormError(errorMessage(error));
    } finally {
      setSaving(false);
    }
  }

  return (
    <DialogPrimitive.Root open onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={DIALOG_OVERLAY_CLASS} />
        <DialogPrimitive.Content
          aria-describedby={undefined}
          className={cn(
            DIALOG_CONTENT_CLASS,
            "max-h-[calc(100vh-2rem)] max-w-xl overflow-y-auto p-0",
          )}
        >
          <div className="flex items-center justify-between gap-4 border-b border-border px-4 py-3">
            <div className="inline-flex items-center gap-1.5">
              <DialogPrimitive.Title className="text-sm font-medium">
                {editing ? "Edit Credential" : "Add Provider Credential"}
              </DialogPrimitive.Title>
              <HelpTooltip label="About Provider Credentials">
                Saved keys can't be viewed again, only replaced.
              </HelpTooltip>
            </div>
            <DialogPrimitive.Close asChild>
              <button
                type="button"
                aria-label="Close Credential Dialog"
                disabled={saving}
                className="inline-flex size-7 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                <X className="size-4" aria-hidden="true" />
              </button>
            </DialogPrimitive.Close>
          </div>

          <form onSubmit={handleSubmit}>
            <fieldset className="space-y-4 px-4 py-4" disabled={disabled || saving}>
              {!editing ? (
                <Field label="Provider" htmlFor="provider-credential-provider">
                  <DropdownSelect
                    value={selectedProvider}
                    onValueChange={(value) => {
                      setSelectedProvider(value);
                      setAuthScheme((current) =>
                        value === "amazon-bedrock" && current !== "azure_api_key"
                          ? current
                          : defaultAuthScheme(value),
                      );
                    }}
                    options={[
                      ...providerOptions,
                      { value: CUSTOM_PROVIDER_VALUE, label: "Custom Provider" },
                    ]}
                    ariaLabel="Provider"
                    className="h-9 w-full justify-between px-2 text-sm"
                  />
                </Field>
              ) : (
                <div>
                  <p className="text-xs text-faint">
                    Provider
                  </p>
                  <p className="mt-1 text-sm">{effectiveProviderName}</p>
                </div>
              )}

              {customProvider ? (
                <Field label="Provider Slug" htmlFor="provider-credential-slug">
                  <Input
                    id="provider-credential-slug"
                    value={customProviderSlug}
                    onChange={(event) => setCustomProviderSlug(event.target.value)}
                    placeholder="acme"
                    autoCapitalize="none"
                    autoCorrect="off"
                  />
                </Field>
              ) : null}

              <Field label="Credential Name" htmlFor="provider-credential-label">
                <Input
                  id="provider-credential-label"
                  value={label}
                  onChange={(event) => setLabel(event.target.value)}
                  placeholder={`${effectiveProviderName} Production`}
                  autoFocus
                />
              </Field>

              {effectiveProvider === "amazon-bedrock" && !editing ? (
                <div>
                  <p className="mb-2 text-xs text-faint">
                    Authentication
                  </p>
                  <div
                    className="inline-flex h-9 overflow-hidden rounded-md border border-input bg-muted/30 text-[13px]"
                    role="group"
                    aria-label="Authentication Type"
                  >
                    {authSchemeOptions.map((value) => (
                      <button
                        key={value}
                        type="button"
                        aria-pressed={authScheme === value}
                        onClick={() => setAuthScheme(value)}
                        className={cn(
                          "border-l border-border px-3 first:border-l-0",
                          authScheme === value
                            ? "bg-foreground/15 text-foreground"
                            : "text-muted-foreground hover:bg-foreground/5 hover:text-foreground",
                        )}
                      >
                        {AUTH_SCHEME_LABELS[value]}
                      </button>
                    ))}
                  </div>
                </div>
              ) : null}

              {authScheme === "api_key" ? (
                <Field label="API Key" htmlFor="provider-credential-api-key">
                  <Input
                    id="provider-credential-api-key"
                    type="password"
                    autoComplete="new-password"
                    value={apiKey}
                    onChange={(event) => setApiKey(event.target.value)}
                    placeholder={
                      editing ? "Leave blank to keep current" : "Enter API key"
                    }
                  />
                </Field>
              ) : authScheme === "azure_api_key" ? (
                <div className="space-y-3">
                  <Field label="API Key" htmlFor="provider-credential-api-key">
                    <Input
                      id="provider-credential-api-key"
                      type="password"
                      autoComplete="new-password"
                      value={apiKey}
                      onChange={(event) => setApiKey(event.target.value)}
                      placeholder={
                        editing ? "Leave blank to keep current" : "Enter API key"
                      }
                    />
                  </Field>
                  <Field
                    label="Endpoint"
                    htmlFor="provider-credential-endpoint"
                    help="The Foundry or Azure OpenAI resource endpoint without a path."
                  >
                    <Input
                      id="provider-credential-endpoint"
                      value={endpoint}
                      onChange={(event) => setEndpoint(event.target.value)}
                      placeholder="https://my-resource.services.ai.azure.com"
                      autoCapitalize="none"
                      autoCorrect="off"
                      spellCheck={false}
                      className="font-mono"
                    />
                  </Field>
                </div>
              ) : authScheme === "aws_assume_role" ? (
                <div className="space-y-3">
                  <Field label="Role ARN" htmlFor="provider-credential-role-arn">
                    <Input
                      id="provider-credential-role-arn"
                      value={roleArn}
                      onChange={(event) => setRoleArn(event.target.value)}
                      placeholder="arn:aws:iam::123456789012:role/dari-bedrock"
                      autoCapitalize="none"
                      autoCorrect="off"
                      spellCheck={false}
                      className="font-mono"
                    />
                  </Field>
                  <Field label="AWS Region" htmlFor="provider-credential-region">
                    <Input
                      id="provider-credential-region"
                      value={region}
                      onChange={(event) => setRegion(event.target.value)}
                      placeholder="us-east-1"
                    />
                  </Field>
                  {awsAssumeRole ? (
                    <TrustPolicyBlock trust={awsAssumeRole} />
                  ) : null}
                </div>
              ) : (
                <div className="grid gap-3 sm:grid-cols-2">
                  <Field label="AWS Region" htmlFor="provider-credential-region">
                    <Input
                      id="provider-credential-region"
                      value={region}
                      onChange={(event) => setRegion(event.target.value)}
                      placeholder="us-east-1"
                    />
                  </Field>
                  <Field label="Access Key ID" htmlFor="provider-credential-access-key">
                    <Input
                      id="provider-credential-access-key"
                      type="password"
                      autoComplete="new-password"
                      value={accessKeyId}
                      onChange={(event) => setAccessKeyId(event.target.value)}
                      placeholder={
                        editing ? "Leave blank to keep current" : "AKIA…"
                      }
                    />
                  </Field>
                  <Field label="Secret Access Key" htmlFor="provider-credential-secret-key">
                    <Input
                      id="provider-credential-secret-key"
                      type="password"
                      autoComplete="new-password"
                      value={secretAccessKey}
                      onChange={(event) => setSecretAccessKey(event.target.value)}
                      placeholder={
                        editing ? "Leave blank to keep current" : "Enter secret access key"
                      }
                    />
                  </Field>
                  <Field label="Session Token" htmlFor="provider-credential-session-token">
                    <Input
                      id="provider-credential-session-token"
                      type="password"
                      autoComplete="new-password"
                      value={sessionToken}
                      onChange={(event) => setSessionToken(event.target.value)}
                      placeholder="Optional"
                    />
                  </Field>
                </div>
              )}

              {formError ? (
                <p
                  className="rounded-md border border-destructive/50 bg-destructive/10 p-3 text-xs text-destructive"
                  role="alert"
                >
                  {formError}
                </p>
              ) : null}
            </fieldset>

            <div className="flex justify-end border-t border-border px-4 py-3">
              <Button type="submit" size="sm" disabled={disabled || saving}>
                {saving ? "Saving…" : editing ? "Save Changes" : "Save Credential"}
              </Button>
            </div>
          </form>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

function TrustPolicyBlock({ trust }: { trust: AwsAssumeRoleTrust }) {
  const policy = assumeRoleTrustPolicy(trust);
  const [copied, setCopied] = useState(false);

  async function handleCopy() {
    if (!(await copyTextToClipboard(policy))) return;
    setCopied(true);
    window.setTimeout(() => setCopied(false), 2000);
  }

  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between gap-2">
        <span className="inline-flex items-center gap-1.5 text-xs text-faint">
          Trust Policy
          <HelpTooltip label="About the trust policy">
            Attach this trust policy to the role and allow it to invoke your
            Bedrock models. Dari assumes the role with this External ID on
            every request.
          </HelpTooltip>
        </span>
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="h-7 px-2 text-xs"
          onClick={handleCopy}
        >
          {copied ? (
            <Check className="mr-1.5 size-3 text-brand" aria-hidden="true" />
          ) : (
            <Copy className="mr-1.5 size-3" aria-hidden="true" />
          )}
          {copied ? "Copied" : "Copy"}
        </Button>
      </div>
      <pre className="overflow-x-auto rounded-lg border border-border bg-foreground/[0.03] p-3 font-mono text-xs leading-relaxed text-foreground">
        {policy}
      </pre>
    </div>
  );
}

function Field({
  label,
  htmlFor,
  help,
  children,
}: {
  label: string;
  htmlFor: string;
  help?: string;
  children: ReactNode;
}) {
  return (
    <div className="space-y-1.5">
      <div className="flex items-center gap-1.5">
        <label
          htmlFor={htmlFor}
          className="text-xs text-faint"
        >
          {label}
        </label>
        {help ? (
          <HelpTooltip label={`About ${label}`} compact>
            {help}
          </HelpTooltip>
        ) : null}
      </div>
      {children}
    </div>
  );
}

function credentialLabel(credential: OrganizationCredential | null): string {
  return credential?.label || credential?.name || "";
}

function providerLabel(
  provider: string | null,
  options: ProviderOption[],
): string {
  if (!provider) return "Unknown Provider";
  return (
    options.find((option) => option.value === provider)?.label ??
    humanizeProvider(provider)
  );
}

function humanizeProvider(provider: string): string {
  return provider
    .split(/[-_]+/)
    .filter(Boolean)
    .map((part) => part[0]?.toUpperCase() + part.slice(1))
    .join(" ");
}
