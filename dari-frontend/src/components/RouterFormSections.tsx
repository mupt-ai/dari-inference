import type { ReactNode } from "react";
import { ListOrdered, Plus, X } from "lucide-react";

import { HelpTooltip } from "@/components/EvalFormSections";
import { RouterEvalChecklist } from "@/components/RouterEvalChecklist";
import { RouterModelChecklist } from "@/components/RouterModelChecklist";
import { Button } from "@/components/ui/button";
import { DropdownSelect } from "@/components/ui/dropdown-select";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import type {
  EvalSummary,
  OrganizationCredential,
  RouterModelGroup,
  RoutingStrategy,
} from "@/lib/auth";
import {
  PROVIDER_KEY_MODE_OPTIONS,
  type ProviderKeyMode,
} from "@/lib/routerProviderCredentials";
import {
  CUSTOM_RULES_MAX_COUNT,
  thinkingLevelOptions,
  validateCustomForm,
  type CustomFormState,
  type CustomFormRule,
  type CustomThinkingLevel,
} from "@/lib/routerCustomRules";
import type { ReasoningEffort } from "@/lib/reasoning";
import {
  providerCredentialId,
  providerLabel,
  providerSupportsManagedKey,
  shortModelName,
} from "@/routes/routerModels";

const STRATEGY_OPTIONS: {
  value: RoutingStrategy;
  label: string;
  description: string;
}[] = [
  {
    value: "custom",
    label: "Describe Your Router",
    description: "Your rules choose a model and thinking level for each request.",
  },
  {
    value: "slm",
    label: "Finetuned SLM Router",
    description:
      "A selector model finetuned on coding environments chooses a model and thinking level for each request.",
  },
];

const BOOLEAN_PICKER_OPTIONS = [
  { value: true, label: "Enabled" },
  { value: false, label: "Disabled" },
] as const;

function BooleanPicker({
  value,
  onChange,
  disabled,
  labelledBy,
}: {
  value: boolean;
  onChange: (next: boolean) => void;
  disabled?: boolean;
  labelledBy: string;
}) {
  return (
    <div
      className="inline-flex h-8 shrink-0 overflow-hidden rounded-md border border-border bg-muted/30 text-xs"
      role="group"
      aria-labelledby={labelledBy}
    >
      {BOOLEAN_PICKER_OPTIONS.map((option) => (
        <button
          key={option.label}
          type="button"
          aria-pressed={value === option.value}
          className={`h-full whitespace-nowrap border-l border-border px-2.5 transition-colors first:border-l-0 ${
            value === option.value
              ? "bg-foreground/10 text-foreground"
              : "text-muted-foreground hover:bg-foreground/5 hover:text-foreground"
          }`}
          onClick={() => onChange(option.value)}
          disabled={disabled}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

function BooleanPickerField({
  checked,
  onCheckedChange,
  disabled,
  id,
  label,
  helpLabel,
  helpContent,
}: {
  checked: boolean;
  onCheckedChange: (next: boolean) => void;
  disabled?: boolean;
  id: string;
  label: string;
  helpLabel: string;
  helpContent: ReactNode;
}) {
  const labelId = `${id}-label`;
  return (
    <div
      className={`grid max-w-xl gap-2 sm:grid-cols-[minmax(0,1fr)_max-content] sm:items-center ${
        disabled ? "opacity-60" : ""
      }`}
    >
      <div id={labelId} className="inline-flex items-center gap-1.5">
        <span className="text-sm font-medium text-foreground">{label}</span>
        <HelpTooltip label={helpLabel}>{helpContent}</HelpTooltip>
      </div>
      <BooleanPicker
        value={checked}
        onChange={onCheckedChange}
        disabled={disabled}
        labelledBy={labelId}
      />
    </div>
  );
}

export function RouterSpeculativeRoutingField({
  checked,
  onCheckedChange,
  disabled,
  id = "router-speculative-routing",
}: {
  checked: boolean;
  onCheckedChange: (next: boolean) => void;
  disabled?: boolean;
  id?: string;
}) {
  return (
    <BooleanPickerField
      checked={checked}
      onCheckedChange={onCheckedChange}
      disabled={disabled}
      id={id}
      label="Speculative Routing"
      helpLabel="Speculative Routing Help"
      helpContent={
        <>
          Starts follow-up requests on the previous model while the router decides.
          Streaming requests finish on the model that started them; model changes
          apply on the next turn. Available for Finetuned SLM and Describe Your
          Router configurations.
        </>
      }
    />
  );
}

export function RouterImageCapabilityFilteringField({
  checked,
  onCheckedChange,
  disabled,
  id = "router-image-capability-filtering",
}: {
  checked: boolean;
  onCheckedChange: (next: boolean) => void;
  disabled?: boolean;
  id?: string;
}) {
  return (
    <BooleanPickerField
      checked={checked}
      onCheckedChange={onCheckedChange}
      disabled={disabled}
      id={id}
      label="Image Capability Filtering"
      helpLabel="Image Capability Filtering Help"
      helpContent={
        <>
          Excludes models that cannot accept image input from routing when the
          conversation contains images. When disabled, image requests may route
          to text-only models.
        </>
      }
    />
  );
}

export function RouterPrimaryRetriesField({
  value,
  onValueChange,
  disabled,
  id = "router-primary-retries",
}: {
  value: number;
  onValueChange: (next: number) => void;
  disabled?: boolean;
  id?: string;
}) {
  const labelId = `${id}-label`;
  return (
    <div
      className={`grid max-w-xl gap-2 sm:grid-cols-[minmax(0,1fr)_max-content] sm:items-center ${
        disabled ? "opacity-60" : ""
      }`}
    >
      <div id={labelId} className="inline-flex items-center gap-1.5">
        <span className="text-sm font-medium text-foreground">
          Primary Retries
        </span>
        <HelpTooltip label="Primary Retries Help">
          The number of additional attempts after a transient provider failure.
          A fallback model receives the same retry budget.
        </HelpTooltip>
      </div>
      <DropdownSelect
        value={String(value)}
        onValueChange={(next) => onValueChange(Number(next))}
        options={Array.from({ length: 6 }, (_, retries) => ({
          value: String(retries),
          label: retries === 0 ? "No Retries" : String(retries),
        }))}
        ariaLabel="Primary Retries"
        disabled={disabled}
        className="h-8 w-36 px-2 text-xs font-normal"
      />
    </div>
  );
}

export function RouterModelFallbackField({
  checked,
  onCheckedChange,
  disabled,
  id = "router-model-fallback",
}: {
  checked: boolean;
  onCheckedChange: (next: boolean) => void;
  disabled?: boolean;
  id?: string;
}) {
  return (
    <BooleanPickerField
      checked={checked}
      onCheckedChange={onCheckedChange}
      disabled={disabled}
      id={id}
      label="Fallback Model"
      helpLabel="Fallback Model Help"
      helpContent={
        <>
          After the primary model exhausts its attempts, use the router&apos;s
          second-best eligible model with the same retry budget.
        </>
      }
    />
  );
}

export function RouterFallbackProviderField({
  requiresDifferentProvider,
  onRequiresDifferentProviderChange,
  disabled,
  id = "router-fallback-provider",
}: {
  requiresDifferentProvider: boolean;
  onRequiresDifferentProviderChange: (next: boolean) => void;
  disabled?: boolean;
  id?: string;
}) {
  const labelId = `${id}-label`;
  return (
    <div
      className={`grid max-w-xl gap-2 sm:grid-cols-[minmax(0,1fr)_max-content] sm:items-center ${
        disabled ? "opacity-60" : ""
      }`}
    >
      <div id={labelId} className="inline-flex items-center gap-1.5">
        <span className="text-sm font-medium text-foreground">
          Fallback Provider
        </span>
        <HelpTooltip label="Fallback Provider Help">
          Require the fallback model to use a different provider, or allow the
          router&apos;s second-best model from any provider. If no eligible model
          exists, the request fails after the primary attempts.
        </HelpTooltip>
      </div>
      <DropdownSelect
        value={requiresDifferentProvider ? "different" : "any"}
        onValueChange={(next) =>
          onRequiresDifferentProviderChange(next === "different")
        }
        options={[
          { value: "different", label: "Different Provider" },
          { value: "any", label: "Any Provider" },
        ]}
        ariaLabel="Fallback Provider"
        disabled={disabled}
        className="h-8 w-52 px-2 text-xs font-normal"
      />
    </div>
  );
}

export function RouterPersonalOAuthField({
  checked,
  onCheckedChange,
  disabled,
  id = "router-personal-oauth",
}: {
  checked: boolean;
  onCheckedChange: (next: boolean) => void;
  disabled?: boolean;
  id?: string;
}) {
  return (
    <BooleanPickerField
      checked={checked}
      onCheckedChange={onCheckedChange}
      disabled={disabled}
      id={id}
      label="Use Personal Subscriptions"
      helpLabel="Personal Subscriptions Help"
      helpContent={
        <>
          Uses an attributed user&apos;s supported provider subscriptions when
          available. Disable this to always use the router&apos;s configured provider
          credentials.
        </>
      }
    />
  );
}

export function RouterPersonalOAuthFallbackField({
  checked,
  onCheckedChange,
  disabled,
  id = "router-personal-oauth-fallback",
}: {
  checked: boolean;
  onCheckedChange: (next: boolean) => void;
  disabled?: boolean;
  id?: string;
}) {
  return (
    <BooleanPickerField
      checked={checked}
      onCheckedChange={onCheckedChange}
      disabled={disabled}
      id={id}
      label="Use Router Credential As Fallback"
      helpLabel="Personal Subscriptions Fallback Help"
      helpContent={
        <>
          When a user&apos;s supported provider subscription is unavailable, use the
          router&apos;s configured provider credential. Disable this to reject the
          request instead.
        </>
      }
    />
  );
}

export function RouterModelsKeysSection({
  modelGroups,
  modelCatalogError,
  modelThinkingLevels,
  onModelThinkingLevelsChange,
  fastModels,
  onFastModelsChange,
  modelProviders,
  onModelProvidersChange,
  providers,
  credentials,
  credentialsError,
  providerKeys,
  providerCredentialIds,
  providerKeyModes,
  onProviderKeyChange,
  onProviderCredentialChange,
  onProviderKeyModeChange,
  missingUserKeyProviders,
  missingKeysAction,
  configuredDirectKeyProviders,
  disabled,
  formId,
}: {
  modelGroups: RouterModelGroup[] | null;
  modelCatalogError: string | null;
  modelThinkingLevels: Record<string, ReasoningEffort[]>;
  onModelThinkingLevelsChange: (
    next: Record<string, ReasoningEffort[]>,
  ) => void;
  fastModels: string[];
  onFastModelsChange: (next: string[]) => void;
  modelProviders: Record<string, string>;
  onModelProvidersChange: (next: Record<string, string>) => void;
  providers: string[];
  credentials: OrganizationCredential[] | null;
  credentialsError: string | null;
  providerKeys: Record<string, string>;
  providerCredentialIds: Record<string, string>;
  providerKeyModes: Record<string, ProviderKeyMode>;
  onProviderKeyChange: (provider: string, value: string) => void;
  onProviderCredentialChange: (provider: string, credentialId: string) => void;
  onProviderKeyModeChange: (provider: string, mode: ProviderKeyMode) => void;
  missingUserKeyProviders: string[];
  missingKeysAction: string;
  configuredDirectKeyProviders?: string[];
  disabled: boolean;
  formId: string;
}) {
  const models = Object.keys(modelThinkingLevels);
  return (
    <div>
      {modelCatalogError ? (
        <div className="border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {modelCatalogError}
        </div>
      ) : modelGroups === null ? (
        <p className="text-sm text-muted-foreground" aria-live="polite">
          Loading Models…
        </p>
      ) : (
        <RouterModelChecklist
          groups={modelGroups}
          value={modelThinkingLevels}
          onChange={onModelThinkingLevelsChange}
          fastModels={fastModels}
          onFastModelsChange={onFastModelsChange}
          modelProviders={modelProviders}
          onModelProvidersChange={onModelProvidersChange}
          disabled={disabled}
        />
      )}

      <Separator className="my-6" />

      <RouterProviderKeysFields
        modelGroups={modelGroups}
        selectedModels={models}
        providers={providers}
        credentials={credentials}
        credentialsError={credentialsError}
        providerKeys={providerKeys}
        providerCredentialIds={providerCredentialIds}
        providerKeyModes={providerKeyModes}
        onProviderKeyChange={onProviderKeyChange}
        onProviderCredentialChange={onProviderCredentialChange}
        onProviderKeyModeChange={onProviderKeyModeChange}
        configuredDirectKeyProviders={configuredDirectKeyProviders}
        disabled={disabled}
        formId={formId}
      />
      {missingUserKeyProviders.length > 0 ? (
        <p className="mt-3 text-xs text-destructive">
          Add keys for{" "}
          {missingUserKeyProviders
            .map((provider) => providerLabel(provider, modelGroups))
            .join(", ")}{" "}
          to {missingKeysAction}.
        </p>
      ) : null}
    </div>
  );
}

export function RouterRoutingSection({
  primaryRetries,
  onPrimaryRetriesChange,
  primaryRetriesId,
  modelFallbackEnabled,
  onModelFallbackEnabledChange,
  modelFallbackId,
  fallbackRequiresDifferentProvider,
  onFallbackRequiresDifferentProviderChange,
  fallbackProviderId,
  speculativeRouting,
  onSpeculativeRoutingChange,
  speculativeRoutingId,
  personalOAuthEnabled,
  onPersonalOAuthEnabledChange,
  personalOAuthId,
  personalOAuthFallbackEnabled,
  onPersonalOAuthFallbackEnabledChange,
  personalOAuthFallbackId,
  imageCapabilityFiltering = true,
  onImageCapabilityFilteringChange,
  imageCapabilityFilteringId,
  models,
  modelGroups,
  strategy,
  onStrategyChange,
  modelThinkingLevels,
  custom,
  onCustomChange,
  showRuntimeOptions = true,
  disabled,
}: {
  primaryRetries: number;
  onPrimaryRetriesChange: (next: number) => void;
  primaryRetriesId?: string;
  modelFallbackEnabled: boolean;
  onModelFallbackEnabledChange: (next: boolean) => void;
  modelFallbackId?: string;
  fallbackRequiresDifferentProvider: boolean;
  onFallbackRequiresDifferentProviderChange: (next: boolean) => void;
  fallbackProviderId?: string;
  speculativeRouting: boolean;
  onSpeculativeRoutingChange: (next: boolean) => void;
  speculativeRoutingId?: string;
  personalOAuthEnabled: boolean;
  onPersonalOAuthEnabledChange: (next: boolean) => void;
  personalOAuthId?: string;
  personalOAuthFallbackEnabled: boolean;
  onPersonalOAuthFallbackEnabledChange: (next: boolean) => void;
  personalOAuthFallbackId?: string;
  // Optional because router templates do not carry this setting; their editor
  // hides runtime options and never provides a handler.
  imageCapabilityFiltering?: boolean;
  onImageCapabilityFilteringChange?: (next: boolean) => void;
  imageCapabilityFilteringId?: string;
  models: string[];
  modelGroups: RouterModelGroup[] | null;
  strategy: RoutingStrategy;
  onStrategyChange: (next: RoutingStrategy) => void;
  modelThinkingLevels: Record<string, ReasoningEffort[]>;
  custom: CustomFormState;
  onCustomChange: (next: CustomFormState) => void;
  showRuntimeOptions?: boolean;
  disabled: boolean;
}) {
  return (
    <div>
      <div className="grid gap-3 sm:grid-cols-2">
        {STRATEGY_OPTIONS.map((option) => (
          <button
            key={option.value}
            type="button"
            aria-pressed={strategy === option.value}
            onClick={() => onStrategyChange(option.value)}
            disabled={disabled}
            className={`flex flex-col rounded-md border p-3 text-left transition-colors ${
              strategy === option.value
                ? "border-foreground/40 bg-foreground/5"
                : "border-border hover:bg-foreground/5"
            }`}
          >
            <div className="text-sm font-medium">{option.label}</div>
            <p className="mt-1 text-xs text-muted-foreground">
              {option.description}
            </p>
          </button>
        ))}
      </div>

      {showRuntimeOptions ? (
        <div className="mt-4 space-y-4">
          <RouterPrimaryRetriesField
            value={primaryRetries}
            onValueChange={onPrimaryRetriesChange}
            disabled={disabled}
            id={primaryRetriesId}
          />
          <RouterModelFallbackField
            checked={modelFallbackEnabled}
            onCheckedChange={onModelFallbackEnabledChange}
            disabled={disabled}
            id={modelFallbackId}
          />
          {modelFallbackEnabled ? (
            <RouterFallbackProviderField
              requiresDifferentProvider={fallbackRequiresDifferentProvider}
              onRequiresDifferentProviderChange={
                onFallbackRequiresDifferentProviderChange
              }
              disabled={disabled}
              id={fallbackProviderId}
            />
          ) : null}
        </div>
      ) : null}

      {showRuntimeOptions ? (
        <div className="mt-4">
          <RouterSpeculativeRoutingField
            checked={speculativeRouting}
            onCheckedChange={onSpeculativeRoutingChange}
            disabled={disabled}
            id={speculativeRoutingId}
          />
        </div>
      ) : null}

      {showRuntimeOptions && onImageCapabilityFilteringChange ? (
        <div className="mt-4">
          <RouterImageCapabilityFilteringField
            checked={imageCapabilityFiltering}
            onCheckedChange={onImageCapabilityFilteringChange}
            disabled={disabled}
            id={imageCapabilityFilteringId}
          />
        </div>
      ) : null}

      {showRuntimeOptions &&
      models.some((model) => model.startsWith("openai/")) ? (
        <div className="mt-4">
          <RouterPersonalOAuthField
            checked={personalOAuthEnabled}
            onCheckedChange={onPersonalOAuthEnabledChange}
            disabled={disabled}
            id={personalOAuthId}
          />
        </div>
      ) : null}

      {showRuntimeOptions &&
      personalOAuthEnabled &&
      models.some((model) => model.startsWith("openai/")) ? (
        <div className="mt-4">
          <RouterPersonalOAuthFallbackField
            checked={personalOAuthFallbackEnabled}
            onCheckedChange={onPersonalOAuthFallbackEnabledChange}
            disabled={disabled}
            id={personalOAuthFallbackId}
          />
        </div>
      ) : null}

      {strategy === "custom" ? (
        <>
          <Separator className="my-6" />
          <RouterCustomConfigFields
            models={models}
            modelGroups={modelGroups}
            modelThinkingLevels={modelThinkingLevels}
            custom={custom}
            onCustomChange={onCustomChange}
            disabled={disabled}
          />
        </>
      ) : null}
    </div>
  );
}

export function RouterEvalsSection({
  organizationId,
  evals,
  evalsError,
  evalIds,
  onEvalIdsChange,
  evalScoreImputation,
  onEvalScoreImputationChange,
  modelThinkingLevels,
  disabled,
}: {
  organizationId: string;
  evals: EvalSummary[] | null;
  evalsError: string | null;
  evalIds: string[];
  onEvalIdsChange: (next: string[]) => void;
  evalScoreImputation: boolean;
  onEvalScoreImputationChange: (next: boolean) => void;
  modelThinkingLevels: Record<string, ReasoningEffort[]>;
  disabled: boolean;
}) {
  if (evalsError) {
    return (
      <div className="border border-destructive/50 bg-destructive/10 p-3 text-sm">
        {evalsError}
      </div>
    );
  }
  if (evals === null) {
    return (
      <p className="text-sm text-muted-foreground" aria-live="polite">
        Loading Evals…
      </p>
    );
  }
  return (
    <RouterEvalChecklist
      evals={evals}
      value={evalIds}
      onChange={onEvalIdsChange}
      disabled={disabled}
      organizationId={organizationId}
      modelThinkingLevels={modelThinkingLevels}
      evalScoreImputation={evalScoreImputation}
      onEvalScoreImputationChange={onEvalScoreImputationChange}
    />
  );
}

// Enabled models ordered like the routing runtime evaluates them: most
// expensive first (output price, then input price), unpriced models last.
function modelsByCostDesc(
  models: string[],
  modelGroups: RouterModelGroup[] | null
): { id: string; costLabel: string | null }[] {
  const catalog = new Map(
    (modelGroups ?? []).flatMap((group) =>
      group.models.map((model) => [model.id, model.cost] as const)
    )
  );
  return models
    .map((id) => ({ id, cost: catalog.get(id) ?? null }))
    .sort((a, b) => {
      if (a.cost === null && b.cost === null) return 0;
      if (a.cost === null) return 1;
      if (b.cost === null) return -1;
      if (a.cost.output !== b.cost.output) return b.cost.output - a.cost.output;
      return b.cost.input - a.cost.input;
    })
    .map(({ id, cost }) => ({
      id,
      costLabel: cost ? `$${cost.output}/M out` : null,
    }));
}

function RouterCustomConfigFields({
  models,
  modelGroups,
  modelThinkingLevels,
  custom,
  onCustomChange,
  disabled,
}: {
  models: string[];
  modelGroups: RouterModelGroup[] | null;
  modelThinkingLevels: Record<string, ReasoningEffort[]>;
  custom: CustomFormState;
  onCustomChange: (next: CustomFormState) => void;
  disabled: boolean;
}) {
  const orderedModels = modelsByCostDesc(models, modelGroups);
  const modelOptions = orderedModels.map((model) => ({
    value: model.id,
    label: (
      <span className="flex items-baseline gap-2">
        <span className="truncate">{shortModelName(model.id)}</span>
        {model.costLabel ? (
          <span className="shrink-0 text-xs text-muted-foreground">
            {model.costLabel}
          </span>
        ) : null}
      </span>
    ),
  }));
  const validationError = validateCustomForm(custom, modelThinkingLevels);

  function updateRule(index: number, next: Partial<CustomFormRule>) {
    onCustomChange({
      ...custom,
      rules: custom.rules.map((rule, ruleIndex) =>
        ruleIndex === index ? { ...rule, ...next } : rule
      ),
    });
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2 text-sm font-medium">
        <ListOrdered className="h-4 w-4 text-brand" />
        Custom Rules
      </div>
      {models.length === 0 ? (
        <p className="border border-border bg-muted/20 p-3 text-sm text-muted-foreground">
          Select at least one model on the Models &amp; Keys step to define
          rules.
        </p>
      ) : (
        <>
          <div className="divide-y divide-border border border-border">
            {custom.rules.map((rule, index) => (
              <div
                key={index}
                className="flex flex-col gap-2 p-3 sm:flex-row sm:items-center sm:gap-3"
              >
                <span className="w-10 shrink-0 text-xs uppercase tracking-widest text-muted-foreground">
                  When
                </span>
                <Input
                  value={rule.when}
                  onChange={(event) => updateRule(index, { when: event.target.value })}
                  placeholder="planning and architecture"
                  aria-label={`Rule ${index + 1} Condition`}
                  disabled={disabled}
                  className="h-8 min-w-0 flex-1 px-2 text-sm"
                />
                <span className="w-10 shrink-0 text-xs uppercase tracking-widest text-muted-foreground">
                  Use
                </span>
                <DropdownSelect
                  value={rule.use}
                  onValueChange={(value) => {
                    const levels = modelThinkingLevels[value];
                    updateRule(index, {
                      use: value,
                      thinkingLevel:
                        rule.thinkingLevel === "auto" ||
                        levels?.includes(rule.thinkingLevel)
                          ? rule.thinkingLevel
                          : "auto",
                    });
                  }}
                  options={modelOptions}
                  ariaLabel={`Rule ${index + 1} Model`}
                  placeholder="Select Model"
                  disabled={disabled}
                  className="h-8 w-full px-2 text-sm font-normal sm:w-64"
                />
                <DropdownSelect
                  value={rule.thinkingLevel}
                  onValueChange={(value) =>
                    updateRule(index, {
                      thinkingLevel: value as CustomThinkingLevel,
                    })
                  }
                  options={thinkingLevelOptions(modelThinkingLevels[rule.use])}
                  ariaLabel={`Rule ${index + 1} Thinking Level`}
                  placeholder="Thinking Level"
                  disabled={disabled || !rule.use}
                  className="h-8 w-full px-2 text-sm font-normal sm:w-36"
                />
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() =>
                    onCustomChange({
                      ...custom,
                      rules: custom.rules.filter((_, ruleIndex) => ruleIndex !== index),
                    })
                  }
                  aria-label={`Remove Rule ${index + 1}`}
                  disabled={disabled || custom.rules.length === 1}
                  className="h-8 w-8 shrink-0 self-end px-0 text-muted-foreground hover:text-foreground sm:self-auto"
                >
                  <X className="h-3.5 w-3.5" />
                </Button>
              </div>
            ))}
          </div>

          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() =>
                onCustomChange({
                  ...custom,
                  rules: [
                    ...custom.rules,
                    { when: "", use: "", thinkingLevel: "auto" },
                  ],
                })
              }
              disabled={disabled || custom.rules.length >= CUSTOM_RULES_MAX_COUNT}
            >
              <Plus className="mr-1 h-3.5 w-3.5" />
              Add Rule
            </Button>
            <div className="flex items-center gap-2">
              <span className="text-xs uppercase tracking-widest text-muted-foreground">
                Fallback
              </span>
              <DropdownSelect
                value={custom.defaultModel}
                onValueChange={(value) => {
                  const levels = modelThinkingLevels[value];
                  onCustomChange({
                    ...custom,
                    defaultModel: value,
                    defaultThinkingLevel:
                      custom.defaultThinkingLevel === "auto" ||
                      levels?.includes(custom.defaultThinkingLevel)
                        ? custom.defaultThinkingLevel
                        : "auto",
                  });
                }}
                options={[
                  { value: "", label: "No Fallback" },
                  ...modelOptions,
                ]}
                ariaLabel="Fallback Model"
                placeholder="No Fallback"
                disabled={disabled}
                className="h-8 w-full px-2 text-sm font-normal sm:w-64"
              />
              <DropdownSelect
                value={custom.defaultThinkingLevel}
                onValueChange={(value) =>
                  onCustomChange({
                    ...custom,
                    defaultThinkingLevel: value as CustomThinkingLevel,
                  })
                }
                options={thinkingLevelOptions(
                  modelThinkingLevels[custom.defaultModel],
                )}
                ariaLabel="Fallback Thinking Level"
                placeholder="Thinking Level"
                disabled={disabled || !custom.defaultModel}
                className="h-8 w-full px-2 text-sm font-normal sm:w-36"
              />
            </div>
          </div>

          {validationError ? (
            <p className="text-xs text-destructive">{validationError}</p>
          ) : null}
        </>
      )}
    </div>
  );
}

function RouterProviderKeysFields({
  modelGroups,
  selectedModels,
  providers,
  credentials,
  credentialsError,
  providerKeys,
  providerCredentialIds,
  providerKeyModes,
  onProviderKeyChange,
  onProviderCredentialChange,
  onProviderKeyModeChange,
  disabled,
  configuredDirectKeyProviders = [],
  formId,
}: {
  modelGroups: RouterModelGroup[] | null;
  selectedModels: string[];
  providers: string[];
  credentials: OrganizationCredential[] | null;
  credentialsError: string | null;
  providerKeys: Record<string, string>;
  providerCredentialIds: Record<string, string>;
  providerKeyModes: Record<string, ProviderKeyMode>;
  onProviderKeyChange: (provider: string, value: string) => void;
  onProviderCredentialChange: (provider: string, credentialId: string) => void;
  onProviderKeyModeChange: (provider: string, mode: ProviderKeyMode) => void;
  disabled?: boolean;
  configuredDirectKeyProviders?: string[];
  formId: string;
}) {
  if (providers.length === 0) {
    return (
      <p className="text-sm text-muted-foreground">
        Select at least one model to configure provider keys.
      </p>
    );
  }

  if (modelGroups === null) {
    return (
      <p className="text-sm text-muted-foreground">
        Loading Provider Key Configuration…
      </p>
    );
  }

  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-[max-content_max-content_minmax(0,1fr)] sm:items-center">
      {providers.map((provider) => {
        const hasStoredKey = configuredDirectKeyProviders.includes(provider);
        const label = providerLabel(provider, modelGroups);
        const credentialId = providerCredentialId(
          provider,
          modelGroups,
          selectedModels
        );
        if (credentialId) {
          return (
            <div key={provider} className="flex flex-col gap-2 sm:contents">
              <span className="shrink-0 text-sm text-foreground">{label}</span>
              <span className="text-xs text-muted-foreground sm:col-span-2">
                Uses Credential{" "}
                <code className="text-foreground">{credentialId}</code>
              </span>
            </div>
          );
        }
        const managedAvailable = providerSupportsManagedKey(
          provider,
          modelGroups,
          selectedModels
        );
        const mode = providerKeyModes[provider];
        const compatibleCredentials = (credentials ?? []).filter(
          (credential) =>
            credential.credential_scope === "organization" &&
            credential.credential_kind === "secret"
        );
        return (
          <div key={provider} className="flex flex-col gap-2 sm:contents">
            <span className="shrink-0 text-sm text-foreground">{label}</span>
            <div
              className="inline-flex h-8 shrink-0 overflow-hidden rounded-md border border-border bg-muted/30 text-xs"
              role="group"
              aria-label={`${label} Key Source`}
            >
              {PROVIDER_KEY_MODE_OPTIONS.map((option) => (
                <button
                  key={option.value}
                  type="button"
                  aria-pressed={mode === option.value}
                  className={`h-full whitespace-nowrap border-l border-border px-2.5 transition-colors first:border-l-0 ${
                    mode === option.value
                      ? "bg-foreground/10 text-foreground"
                      : "text-muted-foreground hover:bg-foreground/5 hover:text-foreground"
                  }`}
                  onClick={() => onProviderKeyModeChange(provider, option.value)}
                  disabled={
                    disabled || (option.value === "managed" && !managedAvailable)
                  }
                >
                  {option.label}
                </button>
              ))}
            </div>
            {mode === "existing" ? (
              <div className="min-w-0">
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
                        ? "Select Existing Key"
                        : "No Compatible Credentials"
                  }
                  ariaLabel={`${label} Existing Key`}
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
              <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2 sm:gap-3">
                <Input
                  id={`provider-key-${provider}`}
                  form={formId}
                  type="password"
                  value={providerKeys[provider] ?? ""}
                  onChange={(event) =>
                    onProviderKeyChange(provider, event.target.value)
                  }
                  placeholder={
                    hasStoredKey
                      ? "Leave Blank To Keep Current Key"
                      : `${label} API Key`
                  }
                  aria-label={`${label} API Key`}
                  disabled={disabled}
                  className="h-8 min-w-0 flex-1 basis-48 px-2 font-mono text-sm"
                />
                <span className="shrink-0 border border-border px-2 py-0.5 text-xs text-muted-foreground">
                  {hasStoredKey ? "Configured" : "Required"}
                </span>
              </div>
            ) : (
              <div className="hidden sm:block" />
            )}
          </div>
        );
      })}
    </div>
  );
}
