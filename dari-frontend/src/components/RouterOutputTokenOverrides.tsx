import { useState } from "react";
import { ChevronDown, ChevronRight, Plus, X } from "lucide-react";

import { HelpTooltip } from "@/components/EvalFormSections";
import { Button } from "@/components/ui/button";
import { DropdownSelect } from "@/components/ui/dropdown-select";
import { Input } from "@/components/ui/input";
import type { RouterModelGroup } from "@/lib/auth";
import {
  THINKING_LEVEL_OPTIONS,
  type ReasoningEffort,
} from "@/lib/reasoning";
import {
  addableOverrideModels,
  addOutputTokenOverrideRow,
  removeOutputTokenOverrideRow,
  setOutputTokenOverride,
  type OutputTokenOverrides,
} from "@/lib/routerOutputTokenOverrides";
import {
  catalogModelById,
  modelDisplayName,
  shortModelName,
} from "@/routes/routerModels";

export function RouterOutputTokenOverridesField({
  models,
  modelGroups,
  modelThinkingLevels,
  value,
  onChange,
  disabled,
}: {
  models: string[];
  modelGroups: RouterModelGroup[] | null;
  modelThinkingLevels: Record<string, ReasoningEffort[]>;
  value: OutputTokenOverrides;
  onChange: (next: OutputTokenOverrides) => void;
  disabled?: boolean;
}) {
  const [collapsed, setCollapsed] = useState(true);
  // Independent of the Advanced group's state so collapsing and reopening
  // Advanced brings this section back exactly as it was left.
  const [perStepCollapsed, setPerStepCollapsed] = useState(true);
  const ChevronIcon = collapsed ? ChevronRight : ChevronDown;
  const PerStepChevronIcon = perStepCollapsed ? ChevronRight : ChevronDown;

  return (
    <div className="max-w-4xl">
      <button
        type="button"
        onClick={() => setCollapsed((current) => !current)}
        aria-expanded={!collapsed}
        className="inline-flex items-center gap-2 text-sm font-medium text-foreground transition-colors hover:text-foreground/80"
      >
        <ChevronIcon className="h-4 w-4 text-muted-foreground" />
        Advanced
      </button>
      {collapsed ? null : (
        <div className="mt-3 border-l border-border pl-4">
          <div className="inline-flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => setPerStepCollapsed((current) => !current)}
              aria-expanded={!perStepCollapsed}
              className="inline-flex items-center gap-2 text-sm font-medium text-foreground transition-colors hover:text-foreground/80"
            >
              <PerStepChevronIcon className="h-4 w-4 text-muted-foreground" />
              Per-Step Predicted Output Tokens
            </button>
            <HelpTooltip label="Per-Step Predicted Output Tokens Help">
              Routing cost projections assume each model emits its
              catalog-average output tokens per step. Override those averages
              when your workload&apos;s steps run longer or shorter than the
              default.
            </HelpTooltip>
          </div>
          {perStepCollapsed ? null : (
            <OutputTokenOverridesEditor
              models={models}
              modelGroups={modelGroups}
              modelThinkingLevels={modelThinkingLevels}
              value={value}
              onChange={onChange}
              disabled={disabled}
            />
          )}
        </div>
      )}
    </div>
  );
}

export function OutputTokenOverridesEditor({
  models,
  modelGroups,
  modelThinkingLevels,
  value,
  onChange,
  disabled,
}: {
  models: string[];
  modelGroups: RouterModelGroup[] | null;
  modelThinkingLevels: Record<string, ReasoningEffort[]>;
  value: OutputTokenOverrides;
  onChange: (next: OutputTokenOverrides) => void;
  disabled?: boolean;
}) {
  const rows = models.filter((modelId) => modelId in value);
  const addable = addableOverrideModels(models, value);
  return (
    <div className="mt-3 space-y-3">
      <p className="text-xs text-muted-foreground">
        Empty fields use catalog defaults.
      </p>
      {rows.length > 0 ? (
        <div className="overflow-x-auto border border-border">
          <table className="w-full min-w-[52rem] border-collapse text-left text-sm">
            <thead className="border-b border-border text-xs uppercase tracking-widest text-muted-foreground">
              <tr>
                <th className="min-w-48 px-3 py-2 font-medium">Model</th>
                {THINKING_LEVEL_OPTIONS.map((level) => (
                  <th
                    key={level.value}
                    className="w-20 px-2 py-2 text-center font-medium"
                  >
                    {level.label}
                  </th>
                ))}
                <th className="w-10 px-2 py-2" />
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {rows.map((modelId) => {
                const model = catalogModelById(modelGroups, modelId);
                const catalogDefaults = model?.average_output_tokens ?? null;
                const enabledLevels = new Set(
                  modelThinkingLevels[modelId] ?? [],
                );
                const displayName = model
                  ? modelDisplayName(model)
                  : shortModelName(modelId);
                return (
                  <tr
                    key={modelId}
                    className="transition-colors hover:bg-muted/20"
                  >
                    <td className="px-3 py-2" title={modelId}>
                      <span className="block truncate text-foreground">
                        {displayName}
                      </span>
                      <code className="block truncate text-xs text-muted-foreground">
                        {modelId}
                      </code>
                    </td>
                    {THINKING_LEVEL_OPTIONS.map((level) => {
                      if (!enabledLevels.has(level.value)) {
                        return (
                          <td
                            key={level.value}
                            className="px-2 py-2 text-center text-muted-foreground"
                          >
                            —
                          </td>
                        );
                      }
                      const override = value[modelId]?.[level.value];
                      const fallback = catalogDefaults?.[level.value];
                      return (
                        <td key={level.value} className="px-2 py-2 text-center">
                          <Input
                            value={
                              override === undefined ? "" : String(override)
                            }
                            onChange={(event) =>
                              onChange(
                                setOutputTokenOverride(
                                  value,
                                  modelId,
                                  level.value,
                                  event.target.value,
                                ),
                              )
                            }
                            placeholder={
                              fallback === undefined ? "—" : String(fallback)
                            }
                            inputMode="numeric"
                            maxLength={6}
                            disabled={disabled}
                            aria-label={`${displayName} ${level.label} Output Tokens`}
                            className="h-7 w-16 px-1.5 text-center text-xs"
                          />
                        </td>
                      );
                    })}
                    <td className="px-2 py-2 text-center">
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        className="h-7 w-7 p-0 text-muted-foreground hover:text-foreground"
                        onClick={() =>
                          onChange(removeOutputTokenOverrideRow(value, modelId))
                        }
                        disabled={disabled}
                        aria-label={`Remove ${displayName} Override`}
                      >
                        <X className="h-3.5 w-3.5" />
                      </Button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : null}
      {addable.length > 0 ? (
        <DropdownSelect
          value=""
          onValueChange={(modelId) =>
            onChange(addOutputTokenOverrideRow(value, modelId))
          }
          options={addable.map((modelId) => {
            const model = catalogModelById(modelGroups, modelId);
            return {
              value: modelId,
              label: (
                <span className="flex min-w-0 flex-col text-left">
                  <span className="truncate">
                    {model ? modelDisplayName(model) : shortModelName(modelId)}
                  </span>
                  <code className="truncate text-xs text-muted-foreground">
                    {modelId}
                  </code>
                </span>
              ),
            };
          })}
          ariaLabel="Add Model Override"
          placeholder={
            <span className="inline-flex items-center gap-1.5">
              <Plus className="h-3.5 w-3.5" />
              Add Model Override
            </span>
          }
          disabled={disabled || models.length === 0}
          className="h-8 text-xs"
          contentClassName="min-w-[24rem]"
        />
      ) : null}
    </div>
  );
}
