import { useState, type FormEvent, type ReactNode } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { Check, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DIALOG_CONTENT_CLASS,
  DIALOG_OVERLAY_CLASS,
} from "@/components/ui/dialog-classes";
import { DropdownSelect } from "@/components/ui/dropdown-select";
import { Input } from "@/components/ui/input";
import type {
  AwsSigV4ProviderAuth,
  OrganizationCredential,
  RouterModelGroup,
} from "@/lib/auth";
import {
  emptyAwsSigV4ProviderAuth,
  providerCredentialDraftError,
  PROVIDER_KEY_MODE_OPTIONS,
  type EditableProviderCredentialMode,
  type ProviderKeyMode,
} from "@/lib/routerProviderCredentials";
import { cn } from "@/lib/utils";
import {
  providerCredentialId,
  providerLabel,
  providerSupportsManagedKey,
} from "@/routes/routerModels";

type CredentialDialog =
  | { provider: string; mode: EditableProviderCredentialMode }
  | null;

export function RouterProviderCredentials({
  modelGroups,
  selectedModels,
  providers,
  credentials,
  credentialsError,
  providerKeys,
  providerCredentialIds,
  providerAwsAuth,
  providerKeyModes,
  onProviderAwsAuthChange,
  onProviderKeyChange,
  onProviderCredentialChange,
  onProviderKeyModeChange,
  disabled,
  configuredDirectKeyProviders = [],
  configuredAwsAuthProviders = [],
}: {
  modelGroups: RouterModelGroup[] | null;
  selectedModels: string[];
  providers: string[];
  credentials: OrganizationCredential[] | null;
  credentialsError: string | null;
  providerKeys: Record<string, string>;
  providerCredentialIds: Record<string, string>;
  providerAwsAuth: Record<string, AwsSigV4ProviderAuth>;
  providerKeyModes: Record<string, ProviderKeyMode>;
  onProviderAwsAuthChange: (
    provider: string,
    field: Exclude<keyof AwsSigV4ProviderAuth, "type">,
    value: string,
  ) => void;
  onProviderKeyChange: (provider: string, value: string) => void;
  onProviderCredentialChange: (provider: string, credentialId: string) => void;
  onProviderKeyModeChange: (provider: string, mode: ProviderKeyMode) => void;
  disabled?: boolean;
  configuredDirectKeyProviders?: string[];
  configuredAwsAuthProviders?: string[];
}) {
  const [dialog, setDialog] = useState<CredentialDialog>(null);

  if (providers.length === 0) {
    return (
      <p className="text-sm text-muted-foreground">
        Select at least one model to configure provider credentials.
      </p>
    );
  }

  if (modelGroups === null) {
    return (
      <p className="text-sm text-muted-foreground">
        Loading Provider Credential Configuration…
      </p>
    );
  }

  const compatibleCredentials = (credentials ?? []).filter(
    (credential) =>
      credential.credential_scope === "organization" &&
      credential.credential_kind === "secret",
  );

  return (
    <>
      <div className="divide-y divide-border border border-border bg-card">
        {providers.map((provider) => {
          const label = providerLabel(provider, modelGroups);
          const credentialId = providerCredentialId(
            provider,
            modelGroups,
            selectedModels,
          );
          if (credentialId) {
            return (
              <div
                key={provider}
                className="grid gap-x-4 gap-y-1.5 px-3 py-2.5 sm:grid-cols-[minmax(9rem,11rem)_minmax(0,1fr)] sm:items-center"
              >
                <span className="text-sm text-foreground">{label}</span>
                <span className="text-xs text-muted-foreground">
                  Uses Credential{" "}
                  <code className="text-foreground">{credentialId}</code>
                </span>
              </div>
            );
          }

          const mode = providerKeyModes[provider];
          const hasStoredKey = configuredDirectKeyProviders.includes(provider);
          const hasStoredAwsAuth = configuredAwsAuthProviders.includes(provider);
          const managedAvailable = providerSupportsManagedKey(
            provider,
            modelGroups,
            selectedModels,
          );
          const draftKeyPresent = Boolean(providerKeys[provider]?.trim());
          const awsDraft = providerAwsAuth[provider];
          const awsSecretsChanged = Boolean(
            awsDraft?.access_key_id.trim() ||
              awsDraft?.secret_access_key.trim() ||
              awsDraft?.session_token?.trim(),
          );
          const awsRegion = awsDraft?.region.trim();
          const awsReplacementReady = Boolean(
            awsDraft?.access_key_id.trim() &&
              awsDraft.secret_access_key.trim() &&
              awsRegion,
          );

          return (
            <div
              key={provider}
              className="grid gap-x-4 gap-y-2 px-3 py-2.5 sm:grid-cols-[minmax(9rem,11rem)_minmax(0,1fr)] sm:items-center"
            >
              <span className="text-sm text-foreground">{label}</span>

              <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2">
                <div
                  className="inline-flex h-8 shrink-0 border border-border bg-muted/30 text-xs"
                  role="group"
                  aria-label={`${label} Credential Source`}
                >
                  {PROVIDER_KEY_MODE_OPTIONS.filter(
                    (option) =>
                      option.value !== "aws_sigv4" || provider === "amazon-bedrock",
                  ).map((option) => (
                    <button
                      key={option.value}
                      type="button"
                      aria-pressed={mode === option.value}
                      aria-haspopup={
                        option.value === "new" || option.value === "aws_sigv4"
                          ? "dialog"
                          : undefined
                      }
                      className={cn(
                        "h-full whitespace-nowrap border-l border-border px-2.5",
                        "transition-colors first:border-l-0",
                        mode === option.value
                          ? "bg-foreground/10 text-foreground"
                          : "text-muted-foreground hover:bg-foreground/5 hover:text-foreground",
                      )}
                      onClick={() => {
                        if (option.value === "new" || option.value === "aws_sigv4") {
                          setDialog({ provider, mode: option.value });
                          return;
                        }
                        onProviderKeyModeChange(provider, option.value);
                      }}
                      disabled={
                        disabled ||
                        (option.value === "managed" && !managedAvailable)
                      }
                    >
                      {option.label}
                    </button>
                  ))}
                </div>

                {mode === "existing" ? (
                  <div className="min-w-0 flex-1 basis-52">
                    <DropdownSelect
                      value={providerCredentialIds[provider] ?? ""}
                      onValueChange={(value) =>
                        onProviderCredentialChange(provider, value)
                      }
                      options={compatibleCredentials.map((credential) => ({
                        value: credential.id,
                        label: credential.name,
                      }))}
                      placeholder={
                        credentials === null
                          ? "Loading Credentials…"
                          : compatibleCredentials.length > 0
                            ? "Select Saved Credential"
                            : "No Compatible Credentials"
                      }
                      ariaLabel={`${label} Saved Credential`}
                      disabled={
                        disabled ||
                        credentials === null ||
                        compatibleCredentials.length === 0
                      }
                      className="h-8 w-full justify-between px-2 font-mono text-xs"
                    />
                    {credentialsError ? (
                      <p className="mt-1.5 text-xs text-destructive">
                        Credentials could not be loaded.
                      </p>
                    ) : null}
                  </div>
                ) : mode === "new" ? (
                  <CredentialStatus
                    tone={draftKeyPresent ? "ready" : hasStoredKey ? "set" : "required"}
                  >
                    {draftKeyPresent ? "Key Ready" : hasStoredKey ? "Key Set" : "Key Required"}
                  </CredentialStatus>
                ) : mode === "aws_sigv4" ? (
                  <CredentialStatus
                    tone={
                      awsSecretsChanged && !awsReplacementReady
                        ? "error"
                        : awsReplacementReady
                          ? "ready"
                          : hasStoredAwsAuth
                            ? "set"
                            : "required"
                    }
                  >
                    {awsSecretsChanged && !awsReplacementReady
                      ? "Incomplete"
                      : awsReplacementReady
                        ? `IAM Ready · ${awsRegion}`
                        : hasStoredAwsAuth
                          ? awsRegion
                            ? `AWS IAM · ${awsRegion}`
                            : "AWS IAM"
                          : "IAM Required"}
                  </CredentialStatus>
                ) : null}
              </div>
            </div>
          );
        })}
      </div>

      {dialog ? (
        <ProviderCredentialDialog
          key={`${dialog.provider}-${dialog.mode}`}
          provider={dialog.provider}
          providerLabel={providerLabel(dialog.provider, modelGroups)}
          mode={dialog.mode}
          apiKey={providerKeys[dialog.provider] ?? ""}
          awsAuth={
            providerAwsAuth[dialog.provider] ?? emptyAwsSigV4ProviderAuth()
          }
          hasStoredSecret={
            dialog.mode === "new"
              ? configuredDirectKeyProviders.includes(dialog.provider)
              : configuredAwsAuthProviders.includes(dialog.provider)
          }
          disabled={disabled}
          onApiKeyChange={(value) => onProviderKeyChange(dialog.provider, value)}
          onAwsAuthChange={(field, value) =>
            onProviderAwsAuthChange(dialog.provider, field, value)
          }
          onApply={() =>
            onProviderKeyModeChange(dialog.provider, dialog.mode)
          }
          onOpenChange={(open) => {
            if (!open) setDialog(null);
          }}
        />
      ) : null}
    </>
  );
}

function CredentialStatus({
  tone,
  children,
}: {
  tone: "set" | "ready" | "required" | "error";
  children: ReactNode;
}) {
  const configured = tone === "set" || tone === "ready";
  return (
    <p
      className={cn(
        "ml-auto flex items-center gap-1.5 whitespace-nowrap text-xs",
        tone === "required"
          ? "text-brand"
          : tone === "error"
            ? "text-destructive"
            : tone === "ready"
              ? "text-foreground"
              : "text-muted-foreground",
      )}
    >
      {children}
      {configured ? (
        <Check className="size-3.5 text-brand" aria-hidden="true" />
      ) : null}
    </p>
  );
}

export function ProviderCredentialDialog({
  provider,
  providerLabel: label,
  mode,
  apiKey,
  awsAuth,
  hasStoredSecret,
  disabled,
  onApiKeyChange,
  onAwsAuthChange,
  onApply,
  onOpenChange,
}: {
  provider: string;
  providerLabel: string;
  mode: EditableProviderCredentialMode;
  apiKey: string;
  awsAuth: AwsSigV4ProviderAuth;
  hasStoredSecret: boolean;
  disabled?: boolean;
  onApiKeyChange: (value: string) => void;
  onAwsAuthChange: (
    field: Exclude<keyof AwsSigV4ProviderAuth, "type">,
    value: string,
  ) => void;
  onApply: () => void;
  onOpenChange: (open: boolean) => void;
}) {
  const isAws = mode === "aws_sigv4";
  const title = isAws ? `${label} AWS IAM Credentials` : `${label} API Key`;
  const [apiKeyDraft, setApiKeyDraft] = useState(apiKey);
  const [awsAuthDraft, setAwsAuthDraft] = useState(awsAuth);
  const [validationError, setValidationError] = useState<string | null>(null);

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const error = providerCredentialDraftError({
      mode,
      apiKey: apiKeyDraft,
      awsAuth: awsAuthDraft,
      hasStoredSecret,
    });
    if (error) {
      setValidationError(error);
      return;
    }

    if (isAws) {
      onAwsAuthChange("access_key_id", awsAuthDraft.access_key_id);
      onAwsAuthChange("secret_access_key", awsAuthDraft.secret_access_key);
      onAwsAuthChange("session_token", awsAuthDraft.session_token ?? "");
      onAwsAuthChange("region", awsAuthDraft.region);
    } else {
      onApiKeyChange(apiKeyDraft);
    }
    onApply();
    onOpenChange(false);
  }

  function handleAwsAuthChange(
    field: Exclude<keyof AwsSigV4ProviderAuth, "type">,
    value: string,
  ) {
    setValidationError(null);
    setAwsAuthDraft((current) => ({ ...current, [field]: value }));
  }

  return (
    <DialogPrimitive.Root open onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={DIALOG_OVERLAY_CLASS} />
        <DialogPrimitive.Content
          className={cn(
            DIALOG_CONTENT_CLASS,
            "max-h-[min(44rem,calc(100vh-2rem))] overflow-y-auto",
            isAws ? "max-w-lg" : "max-w-md",
            "border border-border p-0 shadow-none",
          )}
          onOpenAutoFocus={(event) => {
            if (disabled) event.preventDefault();
          }}
        >
          <div className="flex items-center justify-between gap-4 border-b border-border px-4 py-3">
            <div className="min-w-0">
              <DialogPrimitive.Title className="truncate text-sm font-medium text-foreground">
                {title}
              </DialogPrimitive.Title>
              <DialogPrimitive.Description className="sr-only">
                {isAws
                  ? "Enter AWS IAM credentials for this router."
                  : "Enter the API key used by this router."}
              </DialogPrimitive.Description>
            </div>
            <DialogPrimitive.Close asChild>
              <button
                type="button"
                aria-label="Close Credential Dialog"
                disabled={disabled}
                className={cn(
                  "inline-flex size-7 shrink-0 items-center justify-center",
                  "text-muted-foreground transition-colors hover:bg-accent",
                  "hover:text-foreground focus-visible:outline-none",
                  "focus-visible:ring-1 focus-visible:ring-ring",
                  "disabled:pointer-events-none disabled:opacity-50",
                )}
              >
                <X className="size-4" aria-hidden="true" />
              </button>
            </DialogPrimitive.Close>
          </div>

          <form onSubmit={handleSubmit}>
            <fieldset className="space-y-4 px-4 py-4" disabled={disabled}>
              <legend className="sr-only">{title}</legend>
              {isAws ? (
                <AwsCredentialFields
                  provider={provider}
                  auth={awsAuthDraft}
                  hasStoredSecret={hasStoredSecret}
                  onChange={handleAwsAuthChange}
                />
              ) : (
                <SecretField
                  id={`provider-key-${provider}`}
                  label="API Key"
                  value={apiKeyDraft}
                  autoComplete="new-password"
                  placeholder={hasStoredSecret ? "Unchanged" : `${label} API Key`}
                  help={
                    hasStoredSecret
                      ? "Stored key is hidden. Leave blank to keep it."
                      : undefined
                  }
                  autoFocus
                  onChange={(value) => {
                    setValidationError(null);
                    setApiKeyDraft(value);
                  }}
                />
              )}
              {validationError ? (
                <p
                  className={cn(
                    "border border-destructive/50 bg-destructive/10 p-3",
                    "text-xs leading-5 text-destructive",
                  )}
                  role="alert"
                >
                  {validationError}
                </p>
              ) : null}
            </fieldset>

            <div className="flex justify-end border-t border-border px-4 py-3">
              <Button type="submit" size="sm" disabled={disabled}>
                Apply
              </Button>
            </div>
          </form>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

function AwsCredentialFields({
  provider,
  auth,
  hasStoredSecret,
  onChange,
}: {
  provider: string;
  auth: AwsSigV4ProviderAuth;
  hasStoredSecret: boolean;
  onChange: (
    field: Exclude<keyof AwsSigV4ProviderAuth, "type">,
    value: string,
  ) => void;
}) {
  return (
    <>
      {hasStoredSecret ? (
        <p className="text-xs text-muted-foreground">
          Stored values are hidden. Leave credential fields blank to keep them.
        </p>
      ) : null}
      <div className="grid gap-3 sm:grid-cols-2">
        <label htmlFor={`provider-aws-region-${provider}`} className="block">
          <span className="flex items-center justify-between gap-3 text-[11px] uppercase tracking-widest text-muted-foreground">
            AWS Region
          </span>
          <Input
            id={`provider-aws-region-${provider}`}
            type="text"
            autoComplete="off"
            value={auth.region}
            onChange={(event) => onChange("region", event.target.value)}
            placeholder="us-east-1"
            className="mt-1.5 h-9 font-mono text-xs"
          />
        </label>
        <SecretField
          id={`provider-aws-access-key-id-${provider}`}
          label="Access Key ID"
          value={auth.access_key_id}
          autoComplete="off"
          placeholder={hasStoredSecret ? "Unchanged" : "AKIA…"}
          autoFocus
          onChange={(value) => onChange("access_key_id", value)}
        />
        <SecretField
          id={`provider-aws-secret-access-key-${provider}`}
          label="Secret Access Key"
          value={auth.secret_access_key}
          autoComplete="new-password"
          placeholder={hasStoredSecret ? "Unchanged" : "Enter Secret"}
          onChange={(value) => onChange("secret_access_key", value)}
        />
        <SecretField
          id={`provider-aws-session-token-${provider}`}
          label="Session Token"
          optional
          value={auth.session_token ?? ""}
          autoComplete="off"
          placeholder={hasStoredSecret ? "Unchanged" : "Optional Session Token"}
          onChange={(value) => onChange("session_token", value)}
        />
      </div>
    </>
  );
}

function SecretField({
  id,
  label,
  value,
  placeholder,
  help,
  autoComplete,
  optional = false,
  autoFocus = false,
  onChange,
}: {
  id: string;
  label: string;
  value: string;
  placeholder: string;
  help?: string;
  autoComplete: "off" | "new-password";
  optional?: boolean;
  autoFocus?: boolean;
  onChange: (value: string) => void;
}) {
  return (
    <label htmlFor={id} className="block">
      <span className="flex items-center justify-between gap-3 text-[11px] uppercase tracking-widest text-muted-foreground">
        {label}
        {optional ? <span>Optional</span> : null}
      </span>
      <Input
        id={id}
        type="password"
        autoComplete={autoComplete}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder={placeholder}
        className="mt-1.5 h-9 font-mono text-xs"
        autoFocus={autoFocus}
      />
      {help ? (
        <span className="mt-1.5 block text-xs text-muted-foreground">
          {help}
        </span>
      ) : null}
    </label>
  );
}
