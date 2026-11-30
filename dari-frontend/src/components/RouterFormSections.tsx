import { useState, type ReactNode } from "react";
import { ChevronDown, Plus, X } from "lucide-react";

import { HelpTooltip } from "@/components/EvalFormSections";
import { RouterModelChecklist } from "@/components/RouterModelChecklist";
import { RouterOutputTokenOverridesField } from "@/components/RouterOutputTokenOverrides";
import { Button } from "@/components/ui/button";
import { DropdownSelect } from "@/components/ui/dropdown-select";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import type {
  ModelSource,
  OrganizationCredential,
  RouterModelGroup,
  RouterModelSuggestion,
  RouterRoleModels,
  RouterRolePrompts,
} from "@/lib/auth";
import { type RouterModelSuggestionId } from "@/lib/routerModelSuggestions";
import {
  CUSTOM_RULES_MAX_COUNT,
  ROLE_PROMPT_MAX_LENGTH,
  enabledRoleModels,
  thinkingLevelOptions,
  validateCustomForm,
  type CustomFormState,
  type CustomFormRule,
  type CustomThinkingLevel,
} from "@/lib/routerCustomRules";
import type { ReasoningEffort } from "@/lib/reasoning";
import type { OutputTokenOverrides } from "@/lib/routerOutputTokenOverrides";
import {
  providerLabel,
  shortModelName,
} from "@/routes/routerModels";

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
      className="inline-flex h-8 shrink-0 overflow-hidden rounded-md border border-input bg-muted/30 text-[13px]"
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
              ? "bg-foreground/15 text-foreground"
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
          apply on the next turn.
        </>
      }
    />
  );
}

export function RouterSessionPinningField({
  checked,
  onCheckedChange,
  disabled,
  id = "router-session-pinning",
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
      label="Pin Model Per Session"
      helpLabel="Pin Model Per Session Help"
      helpContent={
        <>
          Route once when a session starts and keep that model for the whole
          session. Each subagent is routed on its own when it starts, then keeps
          its model. Speculative routing and leases don't apply while pinning is
          on.
        </>
      }
    />
  );
}

export function RouterNativeCompactionField({
  checked,
  onCheckedChange,
  disabled,
  id = "router-native-compaction",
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
      label="Native Compaction"
      helpLabel="Native Compaction Help"
      helpContent={
        <>
          Let Codex compact context server-side with the provider's native
          compaction. Requests carrying compaction state are routed only to
          models that support it.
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

export function RouterEvalScoreImputationField({
  checked,
  onCheckedChange,
  disabled,
  id = "router-eval-score-imputation",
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
      label="Impute Missing Scores"
      helpLabel="Impute Missing Scores Help"
      helpContent={
        <>
          Dari picks the relevant evals for each request automatically. When a
          model and thinking level has no score on one of them, estimate it from
          thinking-level relationships within the model owner&apos;s provider, or
          from an explicitly mapped previous model version. Measured scores stay
          unchanged.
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

export function RouterResetMinHoursField({
  value,
  onValueChange,
  disabled,
  id = "router-reset-min-hours",
}: {
  value: number;
  onValueChange: (next: number) => void;
  disabled?: boolean;
  id?: string;
}) {
  return (
    <div
      className={`grid max-w-xl gap-2 sm:grid-cols-[minmax(0,1fr)_max-content] sm:items-center ${
        disabled ? "opacity-60" : ""
      }`}
    >
      <div className="inline-flex items-center gap-1.5">
        <label htmlFor={id} className="text-sm font-medium text-foreground">
          Banked Reset Threshold (Hours)
        </label>
        <HelpTooltip label="Banked Reset Threshold Help">
          A model that uses banked resets spends one only when its plan would
          otherwise be out at least this many hours, or when the reset would
          expire first.
        </HelpTooltip>
      </div>
      <Input
        id={id}
        type="number"
        min={0}
        step={1}
        value={value}
        onChange={(event) =>
          onValueChange(Math.max(0, Math.floor(Number(event.target.value) || 0)))
        }
        disabled={disabled}
        className="h-8 w-36 px-2 text-xs"
      />
    </div>
  );
}

export function RouterModelSuggestionPicker({
  suggestions,
  value,
  onSelect,
  onCustom,
  disabled,
}: {
  suggestions: RouterModelSuggestion[];
  value: RouterModelSuggestionId | null;
  onSelect: (next: RouterModelSuggestionId) => void;
  onCustom: () => void;
  disabled?: boolean;
}) {
  return (
    <div
      className="grid gap-3 sm:grid-cols-4"
      role="group"
      aria-label="Suggested Models"
    >
      {suggestions.map((suggestion) => (
          <button
            key={suggestion.id}
            type="button"
            aria-pressed={value === suggestion.id}
            onClick={() => onSelect(suggestion.id)}
            disabled={disabled}
            className={`flex flex-col rounded-md border p-3 text-left transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
              value === suggestion.id
                ? "border-foreground/40 bg-foreground/5"
                : "border-border hover:bg-foreground/5"
            }`}
          >
            <div className="text-sm font-medium">{suggestion.label}</div>
            <p className="mt-1 text-xs text-muted-foreground">
              {suggestion.description}
            </p>
          </button>
        ))}
      <button
        type="button"
        aria-pressed={value === null}
        onClick={onCustom}
        disabled={disabled}
        className={`flex flex-col rounded-md border p-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50 ${
          value === null
            ? "border-foreground/40 bg-foreground/5"
            : "border-border hover:bg-foreground/5"
        }`}
      >
        <div className="text-sm font-medium">Custom</div>
        <p className="mt-1 text-xs text-muted-foreground">
          Pick models yourself below.
        </p>
      </button>
    </div>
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
  credentials,
  credentialsError,
  providerCredentialIds,
  onProviderCredentialChange,
  modelSources,
  onModelSourcesChange,
  missingUserKeyProviders,
  missingKeysAction,
  disabled,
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
  credentials: OrganizationCredential[] | null;
  credentialsError: string | null;
  providerCredentialIds: Record<string, string>;
  onProviderCredentialChange: (provider: string, credentialId: string) => void;
  modelSources: Record<string, ModelSource[]>;
  onModelSourcesChange: (model: string, sources: ModelSource[]) => void;
  missingUserKeyProviders: string[];
  missingKeysAction: string;
  disabled: boolean;
}) {
  return (
    <div>
      {modelCatalogError ? (
        <div className="rounded-md border border-destructive/50 bg-destructive/10 p-3 text-sm">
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
          credentials={credentials}
          credentialsError={credentialsError}
          providerCredentialIds={providerCredentialIds}
          onProviderCredentialChange={onProviderCredentialChange}
          modelSources={modelSources}
          onModelSourcesChange={onModelSourcesChange}
          disabled={disabled}
        />
      )}
      {missingUserKeyProviders.length > 0 ? (
        <p className="mt-3 text-xs text-destructive">
          Add credentials for{" "}
          {missingUserKeyProviders
            .map((provider) => providerLabel(provider, modelGroups))
            .join(", ")}{" "}
          to {missingKeysAction}.
        </p>
      ) : null}
    </div>
  );
}

export function RouterAdvancedSettings({
  idPrefix,
  primaryRetries,
  onPrimaryRetriesChange,
  resetMinHours,
  onResetMinHoursChange,
  speculativeRouting,
  onSpeculativeRoutingChange,
  sessionPinning,
  onSessionPinningChange,
  nativeCompaction,
  onNativeCompactionChange,
  imageCapabilityFiltering,
  onImageCapabilityFilteringChange,
  evalScoreImputation,
  onEvalScoreImputationChange,
  allowLongContext = false,
  onAllowLongContextChange,
  models,
  modelGroups,
  modelThinkingLevels,
  outputTokenOverrides,
  onOutputTokenOverridesChange,
  disabled,
}: {
  idPrefix: string;
  primaryRetries: number;
  onPrimaryRetriesChange: (next: number) => void;
  resetMinHours: number;
  onResetMinHoursChange: (next: number) => void;
  speculativeRouting: boolean;
  onSpeculativeRoutingChange: (next: boolean) => void;
  sessionPinning?: boolean;
  onSessionPinningChange?: (next: boolean) => void;
  nativeCompaction: boolean;
  onNativeCompactionChange: (next: boolean) => void;
  imageCapabilityFiltering: boolean;
  onImageCapabilityFilteringChange: (next: boolean) => void;
  evalScoreImputation: boolean;
  onEvalScoreImputationChange: (next: boolean) => void;
  allowLongContext?: boolean;
  onAllowLongContextChange?: (next: boolean) => void;
  models: string[];
  modelGroups: RouterModelGroup[] | null;
  modelThinkingLevels: Record<string, ReasoningEffort[]>;
  outputTokenOverrides: OutputTokenOverrides;
  onOutputTokenOverridesChange: (next: OutputTokenOverrides) => void;
  disabled: boolean;
}) {
  return (
    <details className="group border border-border bg-card">
      <summary className="flex cursor-pointer list-none items-center justify-between px-4 py-3 text-sm font-medium hover:bg-accent [&::-webkit-details-marker]:hidden">
        Advanced Settings
        <ChevronDown className="h-4 w-4 text-muted-foreground transition-transform group-open:rotate-180" />
      </summary>
      <div className="space-y-4 border-t border-border p-4">
        <p className="text-xs text-muted-foreground">
          These defaults work for most routers. Change them only when you need
          different failure handling or model-specific limits.
        </p>
        <RouterPrimaryRetriesField
          value={primaryRetries}
          onValueChange={onPrimaryRetriesChange}
          disabled={disabled}
          id={`${idPrefix}-primary-retries`}
        />
        <RouterResetMinHoursField
          value={resetMinHours}
          onValueChange={onResetMinHoursChange}
          disabled={disabled}
          id={`${idPrefix}-reset-min-hours`}
        />
        <RouterSpeculativeRoutingField
          checked={speculativeRouting}
          onCheckedChange={onSpeculativeRoutingChange}
          disabled={disabled}
          id={`${idPrefix}-speculative-routing`}
        />
        {sessionPinning !== undefined && onSessionPinningChange ? (
          <RouterSessionPinningField
            checked={sessionPinning}
            onCheckedChange={onSessionPinningChange}
            disabled={disabled}
            id={`${idPrefix}-session-pinning`}
          />
        ) : null}
        <RouterNativeCompactionField
          checked={nativeCompaction}
          onCheckedChange={onNativeCompactionChange}
          disabled={disabled}
          id={`${idPrefix}-native-compaction`}
        />
        <RouterImageCapabilityFilteringField
          checked={imageCapabilityFiltering}
          onCheckedChange={onImageCapabilityFilteringChange}
          disabled={disabled}
          id={`${idPrefix}-image-capability-filtering`}
        />
        <RouterEvalScoreImputationField
          checked={evalScoreImputation}
          onCheckedChange={onEvalScoreImputationChange}
          disabled={disabled}
          id={`${idPrefix}-eval-score-imputation`}
        />
        <BooleanPickerField
          checked={allowLongContext}
          onCheckedChange={(next) => onAllowLongContextChange?.(next)}
          disabled={disabled}
          id={`${idPrefix}-allow-long-context`}
          label="Allow Long Context"
          helpLabel="About Long Context"
          helpContent="Off by default. Allow requests above a provider's standard-price context range. Higher input, cached input, and output rates may apply to the entire request."
        />
        <Separator />
        <RouterOutputTokenOverridesField
          models={models}
          modelGroups={modelGroups}
          modelThinkingLevels={modelThinkingLevels}
          value={outputTokenOverrides}
          onChange={onOutputTokenOverridesChange}
          disabled={disabled}
        />
      </div>
    </details>
  );
}

const ROLE_COLUMNS = "sm:grid-cols-[7rem_15rem_minmax(0,1fr)_2rem]";

const ROLE_ROWS: { role: keyof RouterRoleModels; label: string }[] = [
  { role: "main", label: "Main" },
  { role: "subagent", label: "Subagents" },
];

export function RouterRoutingSection({
  models,
  modelGroups,
  modelThinkingLevels,
  roleModels,
  onRoleModelsChange,
  rolePrompts,
  onRolePromptsChange,
  custom,
  onCustomChange,
  disabled,
}: {
  models: string[];
  modelGroups: RouterModelGroup[] | null;
  modelThinkingLevels: Record<string, ReasoningEffort[]>;
  roleModels: RouterRoleModels;
  onRoleModelsChange: (next: RouterRoleModels) => void;
  rolePrompts: RouterRolePrompts;
  onRolePromptsChange: (next: RouterRolePrompts) => void;
  custom: CustomFormState;
  onCustomChange: (next: CustomFormState) => void;
  disabled: boolean;
}) {
  const modelOptions = modelSelectOptions(models, modelGroups);
  const pinned = enabledRoleModels(roleModels, models);
  const [promptOpen, setPromptOpen] = useState({ main: false, subagent: false });
  const [instructionsOpen, setInstructionsOpen] = useState(
    custom.rules.length > 0,
  );

  return (
    <div className="space-y-6">
      <section className="border border-border bg-card">
        <div className="flex items-center gap-1.5 px-4 py-3">
          <h2 className="text-sm font-medium">Role Rules</h2>
          <HelpTooltip label="About Role Rules">
            A fixed model serves every request from that role without routing.
            A prompt is added to the end of that role&apos;s system prompt on
            every request, routed or fixed, for example to nudge the main agent
            to delegate to subagents. Subagents include Claude Code workflow
            agents. Background work such as compaction gets neither and still
            goes to the cheapest model.
          </HelpTooltip>
        </div>
        <div className={`hidden gap-3 border-t border-border px-4 py-2 text-xs text-faint sm:grid ${ROLE_COLUMNS}`}>
          <span>Role</span>
          <span>Model</span>
          <span>System Prompt</span>
        </div>
        <div className="border-t border-border">
          {ROLE_ROWS.map(({ role, label }) => {
            const showPrompt =
              pinned[role] !== null || Boolean(rolePrompts[role]) || promptOpen[role];
            return (
              <div
                key={role}
                className={`grid grid-cols-1 items-start gap-3 border-b border-border px-4 py-2 last:border-b-0 ${ROLE_COLUMNS}`}
              >
                <span className="flex h-8 items-center text-sm">{label}</span>
                <DropdownSelect
                  value={pinned[role] ?? ""}
                  onValueChange={(value) =>
                    onRoleModelsChange({ ...pinned, [role]: value || null })
                  }
                  options={[{ value: "", label: "Route" }, ...modelOptions]}
                  ariaLabel={`${label} Model`}
                  disabled={disabled}
                  className="h-8 w-full px-2 text-sm font-normal"
                />
                {showPrompt ? (
                  <textarea
                    value={rolePrompts[role] ?? ""}
                    onChange={(event) =>
                      onRolePromptsChange({ ...rolePrompts, [role]: event.target.value })
                    }
                    maxLength={ROLE_PROMPT_MAX_LENGTH}
                    rows={1}
                    placeholder="Appended to the system prompt"
                    aria-label={`${label} Prompt`}
                    disabled={disabled}
                    className="block max-h-40 min-h-8 w-full resize-none rounded-md border border-input bg-background px-2 py-1.5 text-sm leading-[18px] outline-none transition-colors [field-sizing:content] placeholder:text-faint focus-visible:border-ring focus-visible:ring-1 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50"
                  />
                ) : (
                  <button
                    type="button"
                    onClick={() => setPromptOpen({ ...promptOpen, [role]: true })}
                    disabled={disabled}
                    className="flex h-8 items-center gap-1.5 justify-self-start text-[13px] text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-50"
                  >
                    <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                    Add Prompt
                  </button>
                )}
                {rolePrompts[role] || promptOpen[role] ? (
                  <button
                    type="button"
                    onClick={() => {
                      onRolePromptsChange({ ...rolePrompts, [role]: null });
                      setPromptOpen({ ...promptOpen, [role]: false });
                    }}
                    aria-label={`Remove ${label} Prompt`}
                    disabled={disabled}
                    className="inline-flex size-8 items-center justify-center justify-self-end rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-50"
                  >
                    <X className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                ) : null}
              </div>
            );
          })}
        </div>
      </section>

      <section className="border border-border bg-card">
        <div className="flex items-center justify-between gap-4 px-4 py-3">
          <div className="inline-flex items-center gap-1.5">
            <h2 className="text-sm font-medium">Routing Instructions</h2>
            <HelpTooltip label="About Routing Instructions">
              Dari already routes using each model&apos;s evals. Add
              instructions only if you want to steer it. Only roles left on
              Route use them.
            </HelpTooltip>
            {custom.rules.length > 0 ? (
              <span className="ml-1 inline-flex h-5 items-center rounded-sm bg-foreground/[0.07] px-1.5 text-xs tabular-nums text-muted-foreground">
                {custom.rules.length}
              </span>
            ) : null}
          </div>
          <button
            type="button"
            aria-expanded={instructionsOpen}
            aria-controls="router-routing-instructions"
            aria-label={
              instructionsOpen
                ? "Hide Routing Instructions"
                : "Show Routing Instructions"
            }
            onClick={() => setInstructionsOpen((open) => !open)}
            className="-my-1 -mr-2 inline-flex size-8 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          >
            <ChevronDown
              className={`h-4 w-4 transition-transform ${
                instructionsOpen ? "rotate-180" : ""
              }`}
              aria-hidden="true"
            />
          </button>
        </div>
        {instructionsOpen ? (
          <div
            id="router-routing-instructions"
            className="border-t border-border"
          >
            <RouterInstructionFields
              models={models}
              modelOptions={modelOptions}
              modelThinkingLevels={modelThinkingLevels}
              custom={custom}
              onCustomChange={onCustomChange}
              disabled={disabled}
            />
          </div>
        ) : null}
      </section>
    </div>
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

function modelSelectOptions(
  models: string[],
  modelGroups: RouterModelGroup[] | null,
) {
  return modelsByCostDesc(models, modelGroups).map((model) => ({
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
}

const INSTRUCTION_COLUMNS =
  "sm:grid-cols-[minmax(0,1fr)_15rem_7.5rem_2rem]";

function RouterInstructionFields({
  models,
  modelOptions,
  modelThinkingLevels,
  custom,
  onCustomChange,
  disabled,
}: {
  models: string[];
  modelOptions: ReturnType<typeof modelSelectOptions>;
  modelThinkingLevels: Record<string, ReasoningEffort[]>;
  custom: CustomFormState;
  onCustomChange: (next: CustomFormState) => void;
  disabled: boolean;
}) {
  if (models.length === 0) {
    return (
      <p className="px-4 py-3 text-[13px] text-muted-foreground">
        Select at least one model on the Models &amp; Keys step to add
        instructions.
      </p>
    );
  }

  const { rules } = custom;
  const validationError = validateCustomForm(custom, modelThinkingLevels);
  const setRules = (next: CustomFormRule[]) => onCustomChange({ rules: next });
  const updateRule = (index: number, next: Partial<CustomFormRule>) =>
    setRules(rules.map((rule, i) => (i === index ? { ...rule, ...next } : rule)));
  const addRule = () => setRules([...rules, { when: "", use: "", thinkingLevel: "auto" }]);
  const canAdd = !disabled && rules.length < CUSTOM_RULES_MAX_COUNT;

  if (rules.length === 0) {
    return (
      <div className="flex min-h-11 items-center justify-between gap-4 px-4 py-1.5">
        <span className="text-[13px] text-muted-foreground">
          No instructions. Dari routes on evals alone.
        </span>
        <Button type="button" variant="outline" size="sm" onClick={addRule} disabled={!canAdd}>
          <Plus className="mr-1 h-3.5 w-3.5" />
          Add Instruction
        </Button>
      </div>
    );
  }

  return (
    <div>
      <div
        className={`hidden gap-2 border-b border-border px-4 py-2 text-xs text-faint sm:grid ${INSTRUCTION_COLUMNS}`}
      >
        <span>When</span>
        <span>Use</span>
        <span>Thinking</span>
      </div>
      {rules.map((rule, index) => (
        <div
          key={index}
          className={`grid grid-cols-1 gap-2 border-b border-border px-4 py-2 sm:items-center ${INSTRUCTION_COLUMNS}`}
        >
          <Input
            value={rule.when}
            onChange={(event) => updateRule(index, { when: event.target.value })}
            placeholder="Planning and architecture"
            aria-label={`Instruction ${index + 1} Condition`}
            disabled={disabled}
            className="h-8 min-w-0 px-2 text-sm"
          />
          <DropdownSelect
            value={rule.use}
            onValueChange={(value) => {
              const levels = modelThinkingLevels[value];
              updateRule(index, {
                use: value,
                thinkingLevel:
                  rule.thinkingLevel === "auto" || levels?.includes(rule.thinkingLevel)
                    ? rule.thinkingLevel
                    : "auto",
              });
            }}
            options={modelOptions}
            ariaLabel={`Instruction ${index + 1} Model`}
            placeholder="Select Model"
            disabled={disabled}
            className="h-8 w-full px-2 text-sm font-normal"
          />
          <DropdownSelect
            value={rule.thinkingLevel}
            onValueChange={(value) =>
              updateRule(index, { thinkingLevel: value as CustomThinkingLevel })
            }
            options={thinkingLevelOptions(modelThinkingLevels[rule.use])}
            ariaLabel={`Instruction ${index + 1} Thinking Level`}
            placeholder="Thinking"
            disabled={disabled || !rule.use}
            className="h-8 w-full px-2 text-sm font-normal"
          />
          <button
            type="button"
            onClick={() => setRules(rules.filter((_, i) => i !== index))}
            aria-label={`Remove Instruction ${index + 1}`}
            disabled={disabled}
            className="inline-flex size-8 shrink-0 items-center justify-center justify-self-end rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-50"
          >
            <X className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>
      ))}
      <div className="flex min-h-11 items-center justify-between gap-4 px-4 py-1.5">
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={addRule}
          disabled={!canAdd}
          className="-ml-3 text-muted-foreground hover:text-foreground"
        >
          <Plus className="mr-1 h-3.5 w-3.5" />
          Add Instruction
        </Button>
        {validationError ? (
          <span className="text-xs text-destructive">{validationError}</span>
        ) : null}
      </div>
    </div>
  );
}
