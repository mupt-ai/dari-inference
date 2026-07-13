import {
  ArrowRight,
  BarChart3,
  DollarSign,
  ListOrdered,
  Plus,
  Scale,
  SlidersHorizontal,
  Trophy,
  X,
} from "lucide-react";

import { HelpTooltip } from "@/components/EvalFormSections";
import { RouterEvalChecklist } from "@/components/RouterEvalChecklist";
import { RouterModelChecklist } from "@/components/RouterModelChecklist";
import { Button } from "@/components/ui/button";
import { DropdownSelect } from "@/components/ui/dropdown-select";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import { useEvalScoreModels } from "@/hooks/useEvalScoreModels";
import type {
  EvalSummary,
  ProviderKeySource,
  RouterModelGroup,
  RoutingStrategy,
} from "@/lib/auth";
import {
  CUSTOM_RULES_MAX_COUNT,
  validateCustomForm,
  type CustomFormState,
} from "@/lib/routerCustomRules";
import {
  normalizedEvalWeights,
  rawEvalWeight,
  validateHeuristicForm,
  type HeuristicFormState,
} from "@/lib/routerHeuristics";
import {
  THINKING_LEVEL_OPTIONS,
  type ReasoningEffort,
} from "@/lib/reasoning";
import {
  providerCredentialId,
  providerLabel,
  providerSupportsManagedKey,
  resolveProviderKeySource,
  shortModelName,
} from "@/routes/routerModels";

const SOURCE_OPTIONS: { value: ProviderKeySource; label: string }[] = [
  { value: "managed", label: "Managed" },
  { value: "user", label: "Use My Key" },
];

const STRATEGY_OPTIONS: {
  value: RoutingStrategy;
  label: string;
  description: string;
}[] = [
  {
    value: "custom",
    label: "Describe Your Router",
    description: "Your rules choose a model for each request.",
  },
  {
    value: "slm",
    label: "Finetuned SLM Router",
    description:
      "A selector model finetuned on coding environments chooses an enabled model for each request.",
  },
  {
    value: "heuristic",
    label: "Heuristic Router",
    description: "Eval scores and request cost choose the model.",
  },
];

function RouterSpeculativeRoutingField({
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
    <div className={`flex items-center gap-2 ${disabled ? "opacity-60" : ""}`}>
      <Checkbox
        id={id}
        checked={checked}
        onChange={(event) => onCheckedChange(event.target.checked)}
        disabled={disabled}
      />
      <label
        htmlFor={id}
        className={`text-sm font-medium text-foreground ${
          disabled ? "cursor-not-allowed" : "cursor-pointer"
        }`}
      >
        Speculative Routing
      </label>
      <HelpTooltip label="Speculative Routing Help">
        Starts follow-up requests on the previous model while the router decides.
        Streaming requests finish on the model that started them; model changes
        apply on the next turn. Available for Finetuned SLM and Custom routers.
      </HelpTooltip>
    </div>
  );
}

export function RouterModelsKeysSection({
  modelGroups,
  modelCatalogError,
  modelThinkingLevels,
  onModelThinkingLevelsChange,
  providers,
  providerKeys,
  providerKeySources,
  onProviderKeyChange,
  onProviderKeySourceChange,
  missingUserKeyProviders,
  missingKeysAction,
  configuredUserKeyProviders,
  disabled,
  formId,
}: {
  modelGroups: RouterModelGroup[] | null;
  modelCatalogError: string | null;
  modelThinkingLevels: Record<string, ReasoningEffort[]>;
  onModelThinkingLevelsChange: (
    next: Record<string, ReasoningEffort[]>,
  ) => void;
  providers: string[];
  providerKeys: Record<string, string>;
  providerKeySources: Record<string, ProviderKeySource>;
  onProviderKeyChange: (provider: string, value: string) => void;
  onProviderKeySourceChange: (provider: string, source: ProviderKeySource) => void;
  missingUserKeyProviders: string[];
  missingKeysAction: string;
  configuredUserKeyProviders?: string[];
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
          disabled={disabled}
        />
      )}

      <Separator className="my-6" />

      <RouterProviderKeysFields
        modelGroups={modelGroups}
        selectedModels={models}
        providers={providers}
        providerKeys={providerKeys}
        providerKeySources={providerKeySources}
        onProviderKeyChange={onProviderKeyChange}
        onProviderKeySourceChange={onProviderKeySourceChange}
        configuredUserKeyProviders={configuredUserKeyProviders}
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
  organizationId,
  speculativeRouting,
  onSpeculativeRoutingChange,
  speculativeRoutingId,
  evals,
  evalsError,
  evalIds,
  onEvalIdsChange,
  models,
  modelGroups,
  strategy,
  onStrategyChange,
  defaultReasoningEffort,
  onDefaultReasoningEffortChange,
  modelThinkingLevels,
  heuristic,
  onHeuristicChange,
  custom,
  onCustomChange,
  disabled,
}: {
  organizationId: string;
  speculativeRouting: boolean;
  onSpeculativeRoutingChange: (next: boolean) => void;
  speculativeRoutingId?: string;
  evals: EvalSummary[] | null;
  evalsError: string | null;
  evalIds: string[];
  onEvalIdsChange: (next: string[]) => void;
  models: string[];
  modelGroups: RouterModelGroup[] | null;
  strategy: RoutingStrategy;
  onStrategyChange: (next: RoutingStrategy) => void;
  defaultReasoningEffort: ReasoningEffort;
  onDefaultReasoningEffortChange: (next: ReasoningEffort) => void;
  modelThinkingLevels: Record<string, ReasoningEffort[]>;
  heuristic: HeuristicFormState;
  onHeuristicChange: (next: HeuristicFormState) => void;
  custom: CustomFormState;
  onCustomChange: (next: CustomFormState) => void;
  disabled: boolean;
}) {
  return (
    <div>
      <div className="grid gap-3 sm:grid-cols-3">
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

      {strategy !== "heuristic" ? (
        <div className="mt-4">
          <RouterSpeculativeRoutingField
            checked={speculativeRouting}
            onCheckedChange={onSpeculativeRoutingChange}
            disabled={disabled}
            id={speculativeRoutingId}
          />
        </div>
      ) : null}

      <Separator className="my-6" />

      <RouterDefaultThinkingField
        value={defaultReasoningEffort}
        onChange={onDefaultReasoningEffortChange}
        models={models}
        modelThinkingLevels={modelThinkingLevels}
        disabled={disabled}
      />

      <Separator className="my-6" />

      {evalsError ? (
        <div className="border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {evalsError}
        </div>
      ) : evals === null ? (
        <p className="text-sm text-muted-foreground" aria-live="polite">
          Loading Evals…
        </p>
      ) : (
        <RouterEvalChecklist
          evals={evals}
          value={evalIds}
          onChange={onEvalIdsChange}
          disabled={disabled}
        />
      )}

      {strategy === "heuristic" ? (
        <>
          <Separator className="my-6" />
          <RouterHeuristicConfigFields
            organizationId={organizationId}
            evals={evals}
            evalIds={evalIds}
            models={models}
            modelGroups={modelGroups}
            heuristic={heuristic}
            onHeuristicChange={onHeuristicChange}
            disabled={disabled}
          />
        </>
      ) : null}

      {strategy === "custom" ? (
        <>
          <Separator className="my-6" />
          <RouterCustomConfigFields
            models={models}
            modelGroups={modelGroups}
            custom={custom}
            onCustomChange={onCustomChange}
            disabled={disabled}
          />
        </>
      ) : null}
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

function RouterCustomConfigFields({
  models,
  modelGroups,
  custom,
  onCustomChange,
  disabled,
}: {
  models: string[];
  modelGroups: RouterModelGroup[] | null;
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
  const validationError = validateCustomForm(custom, models);

  function updateRule(index: number, next: { when?: string; use?: string }) {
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
                  onValueChange={(value) => updateRule(index, { use: value })}
                  options={modelOptions}
                  ariaLabel={`Rule ${index + 1} Model`}
                  placeholder="Select Model"
                  disabled={disabled}
                  className="h-8 w-full px-2 text-sm font-normal sm:w-72"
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
                  rules: [...custom.rules, { when: "", use: "" }],
                })
              }
              disabled={disabled || custom.rules.length >= CUSTOM_RULES_MAX_COUNT}
            >
              <Plus className="mr-1 h-3.5 w-3.5" />
              Add Rule
            </Button>
            <div className="flex items-center gap-2">
              <span className="text-xs uppercase tracking-widest text-muted-foreground">
                Default
              </span>
              <DropdownSelect
                value={custom.defaultModel}
                onValueChange={(value) =>
                  onCustomChange({ ...custom, defaultModel: value })
                }
                options={[
                  { value: "", label: "No Default" },
                  ...modelOptions,
                ]}
                ariaLabel="Default Model"
                placeholder="No Default"
                disabled={disabled}
                className="h-8 w-full px-2 text-sm font-normal sm:w-72"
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

function RouterDefaultThinkingField({
  value,
  onChange,
  models,
  modelThinkingLevels,
  disabled,
}: {
  value: ReasoningEffort;
  onChange: (next: ReasoningEffort) => void;
  models: string[];
  modelThinkingLevels: Record<string, ReasoningEffort[]>;
  disabled: boolean;
}) {
  const options = THINKING_LEVEL_OPTIONS.filter((option) =>
    models.some((model) => modelThinkingLevels[model]?.includes(option.value)),
  );
  const selected = options.find((option) => option.value === value);
  const compatibleCount = models.filter((model) =>
    modelThinkingLevels[model]?.includes(value),
  ).length;
  return (
    <div className="space-y-2">
      <div className="text-sm font-medium">Default Thinking Level</div>
      <div className="grid gap-3 md:grid-cols-[minmax(0,18rem)_1fr] md:items-center">
        <DropdownSelect
          value={value}
          onValueChange={(next) => onChange(next as ReasoningEffort)}
          options={options.map((option) => ({
            value: option.value,
            label: option.label,
          }))}
          ariaLabel="Default Thinking Level"
          disabled={disabled}
          className="h-9 w-full"
        />
        <p className="text-xs text-muted-foreground">
          {selected?.description} Used when a request omits{" "}
          <code>reasoning_effort</code>. {compatibleCount} of {models.length}{" "}
          selected models support this level.
        </p>
      </div>
    </div>
  );
}

function RouterHeuristicConfigFields({
  organizationId,
  evals,
  evalIds,
  models,
  modelGroups,
  heuristic,
  onHeuristicChange,
  disabled,
}: {
  organizationId: string;
  evals: EvalSummary[] | null;
  evalIds: string[];
  models: string[];
  modelGroups: RouterModelGroup[] | null;
  heuristic: HeuristicFormState;
  onHeuristicChange: (next: HeuristicFormState) => void;
  disabled: boolean;
}) {
  const { scoreModels, error: scoreModelsError } = useEvalScoreModels(
    organizationId,
    evalIds,
    true
  );
  const selectedEvals = evalIds.map((evalId) => ({
    id: evalId,
    name: evals?.find((item) => item.id === evalId)?.name ?? evalId,
  }));
  const validationError = validateHeuristicForm(heuristic, evalIds);
  const normalizedWeights = normalizedEvalWeights(heuristic, evalIds);
  const performanceWeight = Number(heuristic.performanceWeight);
  const performanceWeightValid =
    heuristic.performanceWeight.trim() !== "" &&
    Number.isFinite(performanceWeight) &&
    performanceWeight >= 0 &&
    performanceWeight <= 1;
  const performancePercent = performanceWeightValid
    ? String(Math.round(performanceWeight * 1000) / 10)
    : heuristic.performanceWeight;
  const pricePercentLabel = performanceWeightValid
    ? String(Math.round((1 - performanceWeight) * 1000) / 10)
    : "–";
  const handlePerformancePercentChange = (raw: string) => {
    const parsed = Number(raw.trim());
    const clamped = Math.min(100, Math.max(0, parsed));
    onHeuristicChange({
      ...heuristic,
      performanceWeight:
        raw.trim() !== "" && Number.isFinite(parsed)
          ? String(clamped / 100)
          : raw,
    });
  };
  const unpricedModels = models.filter(
    (model) =>
      !(modelGroups ?? []).some((group) =>
        group.models.some((item) => item.id === model)
      )
  );
  const missingScoreLines =
    scoreModels === null
      ? []
      : selectedEvals.flatMap((selectedEval) => {
          const covered = new Set(scoreModels[selectedEval.id] ?? []);
          const missing = models.filter((model) => !covered.has(model));
          if (missing.length === 0) return [];
          return [
            `${selectedEval.name}: no score for ${missing
              .map(shortModelName)
              .join(", ")}.`,
          ];
        });

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2 text-sm font-medium">
        <SlidersHorizontal className="h-4 w-4 text-brand" />
        Heuristic Flow
      </div>

      <div className="flex flex-col gap-4 xl:flex-row xl:items-center xl:gap-0">
        <div className="flex w-fit min-w-0 max-w-full flex-col gap-3">
          <div className="flex items-center">
            <div className="min-w-0 flex-1 border border-border bg-card p-3">
              <div className="flex items-center gap-2 text-sm font-medium">
                <BarChart3 className="h-3.5 w-3.5 text-muted-foreground" />
                Evals
              </div>
              {selectedEvals.length === 0 ? (
                <p className="mt-2 max-w-xs text-xs text-muted-foreground">
                  No evals imported. Import one above, or set Evals to 0% to
                  route on price alone.
                </p>
              ) : (
                <div className="mt-3 space-y-2.5">
                  {selectedEvals.map((selectedEval) => (
                    <div
                      key={selectedEval.id}
                      className="flex items-center gap-3"
                    >
                      <span className="min-w-0 max-w-md flex-1 truncate pr-3 text-sm text-foreground">
                        {selectedEval.name}
                      </span>
                      <Input
                        type="number"
                        min={0}
                        step={0.1}
                        value={rawEvalWeight(heuristic, selectedEval.id)}
                        onChange={(event) =>
                          onHeuristicChange({
                            ...heuristic,
                            evalWeights: {
                              ...heuristic.evalWeights,
                              [selectedEval.id]: event.target.value,
                            },
                          })
                        }
                        aria-label={`${selectedEval.name} Weight`}
                        disabled={disabled}
                        className="h-7 w-16 border-brand/60 px-1 text-center text-sm [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
                      />
                      <span className="w-9 shrink-0 text-right text-xs text-muted-foreground">
                        {normalizedWeights
                          ? `${Math.round(
                              normalizedWeights[selectedEval.id] * 100
                            )}%`
                          : "–"}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
            <div className="ml-3 flex h-9 w-20 shrink-0 items-center border border-brand/70">
              <Input
                type="number"
                min={0}
                max={100}
                step={5}
                value={performancePercent}
                onChange={(event) =>
                  handlePerformancePercentChange(event.target.value)
                }
                aria-label="Evals Share (%)"
                disabled={disabled}
                className="h-7 w-12 shrink-0 border-0 px-0 text-center text-sm focus-visible:ring-0 [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
              />
              <span className="w-8 shrink-0 text-center text-xs text-muted-foreground">
                %
              </span>
            </div>
            <div className="hidden w-12 shrink-0 justify-center xl:flex">
              <ArrowRight className="h-4 w-4 text-muted-foreground" />
            </div>
          </div>

          <div className="flex items-center">
            <div className="min-w-0 flex-1 border border-border bg-card p-3">
              <div className="flex items-center gap-2 text-sm font-medium">
                <DollarSign className="h-3.5 w-3.5 text-muted-foreground" />
                Input Tokens
              </div>
            </div>
            <div
              className="ml-3 flex h-9 w-20 shrink-0 items-center border border-brand/70"
              aria-label="Input Tokens Share (%)"
            >
              <span className="w-12 shrink-0 text-center text-sm text-foreground">
                {pricePercentLabel}
              </span>
              <span className="w-8 shrink-0 text-center text-xs text-muted-foreground">
                %
              </span>
            </div>
            <div className="hidden w-12 shrink-0 justify-center xl:flex">
              <ArrowRight className="h-4 w-4 text-muted-foreground" />
            </div>
          </div>
        </div>

        <div className="flex items-center">
          <div className="w-44 shrink-0 border border-border bg-card p-3">
            <div className="flex items-center gap-2 text-sm font-medium">
              <Scale className="h-3.5 w-3.5 text-muted-foreground" />
              Final Score
            </div>
            <div className="mt-2 flex h-8 items-center justify-center border border-border text-xs text-muted-foreground">
              Weighted Sum
            </div>
          </div>
          <div className="flex w-12 shrink-0 justify-center">
            <ArrowRight className="h-4 w-4 text-muted-foreground" />
          </div>
          <div className="w-44 shrink-0 border border-border bg-card p-3">
            <div className="flex items-center gap-2 text-sm font-medium">
              <Trophy className="h-3.5 w-3.5 text-muted-foreground" />
              Winner
            </div>
            <div className="mt-2 flex h-8 items-center justify-center border border-brand bg-brand/15 text-xs text-brand">
              Max Score
            </div>
          </div>
        </div>
      </div>

      {validationError ? (
        <p className="text-xs text-destructive">{validationError}</p>
      ) : null}

      {scoreModelsError ? (
        <p className="text-xs text-destructive">
          Could not load eval score coverage: {scoreModelsError}
        </p>
      ) : null}

      {missingScoreLines.length > 0 || unpricedModels.length > 0 ? (
        <div className="space-y-1 border border-border bg-muted/40 p-3 text-xs text-muted-foreground">
          {missingScoreLines.map((line) => (
            <p key={line}>{line} Missing scores count as the lowest score.</p>
          ))}
          {unpricedModels.length > 0 ? (
            <p>
              No catalog price for{" "}
              {unpricedModels.map(shortModelName).join(", ")}. Models without a
              price rank last on price.
            </p>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function RouterProviderKeysFields({
  modelGroups,
  selectedModels,
  providers,
  providerKeys,
  providerKeySources,
  onProviderKeyChange,
  onProviderKeySourceChange,
  disabled,
  configuredUserKeyProviders = [],
  formId,
}: {
  modelGroups: RouterModelGroup[] | null;
  selectedModels: string[];
  providers: string[];
  providerKeys: Record<string, string>;
  providerKeySources: Record<string, ProviderKeySource>;
  onProviderKeyChange: (provider: string, value: string) => void;
  onProviderKeySourceChange: (provider: string, source: ProviderKeySource) => void;
  disabled?: boolean;
  configuredUserKeyProviders?: string[];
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
        const hasStoredKey = configuredUserKeyProviders.includes(provider);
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
        const source = resolveProviderKeySource(
          providerKeySources[provider],
          managedAvailable
        );
        return (
          <div key={provider} className="flex flex-col gap-2 sm:contents">
            <span className="shrink-0 text-sm text-foreground">{label}</span>
            <div
              className="inline-flex h-8 shrink-0 overflow-hidden rounded-md border border-border bg-muted/30 text-xs"
              role="group"
              aria-label={`${label} Key Source`}
            >
              {SOURCE_OPTIONS.map((option) => (
                <button
                  key={option.value}
                  type="button"
                  aria-pressed={source === option.value}
                  className={`h-full whitespace-nowrap border-l border-border px-2.5 transition-colors first:border-l-0 ${
                    source === option.value
                      ? "bg-foreground/10 text-foreground shadow-sm"
                      : "text-muted-foreground hover:bg-foreground/5 hover:text-foreground"
                  }`}
                  onClick={() =>
                    onProviderKeySourceChange(provider, option.value)
                  }
                  disabled={
                    disabled || (option.value === "managed" && !managedAvailable)
                  }
                >
                  {option.label}
                </button>
              ))}
            </div>
            {source === "user" ? (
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
                <span className="shrink-0 rounded-full border border-border px-2 py-0.5 text-xs text-muted-foreground">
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
