import { useMemo, useState, type ButtonHTMLAttributes, type ReactNode } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { ChevronDown, CircleHelp, Plus, Search, Trash2, X } from "lucide-react";
import { Link } from "react-router-dom";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  DIALOG_CONTENT_CLASS,
  DIALOG_OVERLAY_CLASS,
} from "@/components/ui/dialog-classes";
import { DropdownSelect } from "@/components/ui/dropdown-select";
import { Input } from "@/components/ui/input";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import type {
  OrganizationCredential,
  RouterModelGroup,
  SubscriptionFallbackModel,
} from "@/lib/auth";
import type { ProviderKeyMode } from "@/lib/routerProviderCredentials";
import {
  addCanonicalModels,
  canonicalModelRows,
  deselectCanonicalModel,
  modelFamilyLabel,
  selectedOffering,
  selectableCanonicalModelRows,
  selectModelProvider,
  type CanonicalModelOffering,
  type CanonicalModelRow,
  type ProviderSelectionState,
} from "@/lib/routerModelProviderSelection";
import {
  THINKING_LEVEL_OPTIONS,
  thinkingLevelLabel,
  type ReasoningEffort,
} from "@/lib/reasoning";
import {
  SUBSCRIPTION_FALLBACK_PROVIDERS,
  subscriptionFallbackFor,
  subscriptionFallbackOffering,
} from "../lib/subscriptionFallback";
import { cn } from "@/lib/utils";
import { formatCost, providerCredentialId, providerLabel } from "@/routes/routerModels";

export function RouterModelChecklist({
  groups,
  value,
  onChange,
  fastModels,
  onFastModelsChange,
  modelProviders,
  onModelProvidersChange,
  credentials,
  credentialsError,
  providerCredentialIds,
  providerKeyModes,
  onProviderCredentialChange,
  onProviderKeyModeChange,
  subscriptionFallbackModels,
  onSubscriptionFallbackModelsChange,
  disabled,
  readonly,
  modelHref,
}: {
  groups: RouterModelGroup[];
  value?: Record<string, ReasoningEffort[]>;
  onChange?: (next: Record<string, ReasoningEffort[]>) => void;
  fastModels?: string[];
  onFastModelsChange?: (next: string[]) => void;
  modelProviders?: Record<string, string>;
  onModelProvidersChange?: (next: Record<string, string>) => void;
  credentials?: OrganizationCredential[] | null;
  credentialsError?: string | null;
  providerCredentialIds?: Record<string, string>;
  providerKeyModes?: Record<string, ProviderKeyMode>;
  onProviderCredentialChange?: (provider: string, credentialId: string) => void;
  onProviderKeyModeChange?: (provider: string, mode: ProviderKeyMode) => void;
  // Non-null nests an independent "When <provider> Is Exhausted" fallback
  // under each model served by a supported personal subscription.
  subscriptionFallbackModels?: Record<string, SubscriptionFallbackModel> | null;
  onSubscriptionFallbackModelsChange?: (
    next: Record<string, SubscriptionFallbackModel>,
  ) => void;
  disabled?: boolean;
  readonly?: boolean;
  modelHref?: (modelId: string) => string;
}) {
  const [addOpen, setAddOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [pendingModels, setPendingModels] = useState<Set<string>>(new Set());
  const [notice, setNotice] = useState<string | null>(null);
  const rows = useMemo(() => canonicalModelRows(groups), [groups]);
  const selected = useMemo(
    () => new Set(Object.keys(value ?? {}).filter((id) => (value?.[id]?.length ?? 0) > 0)),
    [value],
  );
  const state = {
    modelProviders: modelProviders ?? {},
    modelThinkingLevels: value ?? {},
    fastModels: fastModels ?? [],
  };
  const catalogReadOnly = readonly && value === undefined;
  const rowsById = new Map(rows.map((row) => [row.id, row]));
  const selectedRows = catalogReadOnly
    ? rows
    : [...selected].map((modelId) => rowsById.get(modelId) ?? missingCatalogRow(modelId));
  const normalizedQuery = query.trim().toLowerCase();
  const availableRows = selectableCanonicalModelRows(rows).filter(
    (row) =>
      !normalizedQuery ||
        [
          row.id,
          row.displayName,
          ...row.offerings.map((item) => item.providerLabel),
        ].some((term) => term.toLowerCase().includes(normalizedQuery)),
  );
  const groupedAvailableRows = availableRows.reduce((groupsByProvider, row) => {
    const group = modelFamilyLabel(row.id);
    const groupRows = groupsByProvider.get(group) ?? [];
    groupRows.push(row);
    groupsByProvider.set(group, groupRows);
    return groupsByProvider;
  }, new Map<string, CanonicalModelRow[]>());

  const subscriptionFallbackRowProviders = new Set<string>(
    SUBSCRIPTION_FALLBACK_PROVIDERS,
  );
  const applyState = (next: ProviderSelectionState) => {
    onChange?.(next.modelThinkingLevels);
    onModelProvidersChange?.(next.modelProviders);
    onFastModelsChange?.(next.fastModels);
    if (subscriptionFallbackModels && onSubscriptionFallbackModelsChange) {
      const activeFallbacks = Object.fromEntries(
        Object.entries(subscriptionFallbackModels).filter(([model]) => {
          if (!(model in next.modelThinkingLevels)) return false;
          const row = rowsById.get(model);
          const provider = row
            ? selectedOffering(row, next.modelProviders[model])?.model.provider
            : undefined;
          return provider === undefined ||
            subscriptionFallbackRowProviders.has(provider);
        }),
      );
      onSubscriptionFallbackModelsChange(activeFallbacks);
    }
  };

  const openAddModels = () => {
    setPendingModels(new Set());
    setQuery("");
    setAddOpen(true);
  };

  const addModels = () => {
    const result = addCanonicalModels(state, rows, pendingModels);
    applyState(result);
    setAddOpen(false);
    setNotice(`${result.added} model${result.added === 1 ? "" : "s"} added with native providers.`);
  };

  const switchProvider = (row: (typeof rows)[number], provider: string) => {
    const beforeLevels = state.modelThinkingLevels[row.id] ?? [];
    const hadFastMode = state.fastModels.includes(row.id);
    const next = selectModelProvider(state, row, provider);
    applyState(next);
    const removedLevels = beforeLevels.filter((level) => !next.modelThinkingLevels[row.id]?.includes(level));
    const changes = [];
    if (removedLevels.length) changes.push(`${removedLevels.length} unsupported thinking level${removedLevels.length === 1 ? " was" : "s were"} removed`);
    if (hadFastMode && !next.fastModels.includes(row.id)) changes.push("Fast Mode was disabled");
    setNotice(changes.length ? `${row.displayName}: ${changes.join(" and ")}.` : null);
  };

  return (
    <TooltipProvider>
      <div className="space-y-3">
        {readonly ? null : (
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="text-xs text-muted-foreground">
              {selected.size} Model{selected.size === 1 ? "" : "s"} Selected
            </div>
            <Button type="button" size="sm" onClick={openAddModels} disabled={disabled}>Add Models</Button>
          </div>
        )}

        {notice ? <div role="status" className="border border-brand/40 bg-brand/10 px-3 py-2 text-xs text-brand">{notice}</div> : null}

        {selectedRows.length ? (
          <div className="flex flex-col gap-3">
            {selectedRows.map((row) => {
              const requestedProvider = modelProviders?.[row.id];
              const offering = selectedOffering(row, requestedProvider);
              const rowProvider = offering?.model.provider;
              const unavailable = row.offerings.length === 0 || (requestedProvider !== undefined && !offering);
              const displayOffering = offering ?? row.offerings[0];
              const fastEnabled = (fastModels ?? []).includes(row.id);
              const supportedLevels = THINKING_LEVEL_OPTIONS.filter((level) =>
                displayOffering?.model?.supported_thinking_levels == null || displayOffering?.model?.supported_thinking_levels.includes(level.value),
              );
              const credentialEditing =
                !readonly &&
                providerCredentialIds !== undefined &&
                providerKeyModes !== undefined &&
                onProviderCredentialChange !== undefined &&
                onProviderKeyModeChange !== undefined;
              return (
                <ModelCard
                  key={row.id}
                  row={row}
                  offerings={row.offerings}
                  offering={displayOffering}
                  requestedProvider={requestedProvider}
                  unavailable={unavailable}
                  onProviderChange={(provider) => switchProvider(row, provider)}
                  onRemove={readonly ? null : () => applyState(deselectCanonicalModel(state, row.id))}
                  removeAriaLabel={`Remove ${row.displayName}`}
                  removeTooltip="Remove Model"
                  credentialEditing={credentialEditing}
                  groups={groups}
                  credentials={credentials ?? null}
                  credentialsError={credentialsError ?? null}
                  providerCredentialIds={providerCredentialIds ?? {}}
                  providerKeyModes={providerKeyModes ?? {}}
                  onProviderCredentialChange={onProviderCredentialChange}
                  onProviderKeyModeChange={onProviderKeyModeChange}
                  thinkingLabel={`Thinking Levels for ${row.displayName}`}
                  selectedLevels={value?.[row.id] ?? []}
                  onLevelsChange={(next) => onChange?.({ ...(value ?? {}), [row.id]: next })}
                  readonlyThinkingDisplay={
                    catalogReadOnly
                      ? supportedLevels.map((level) => level.label).join(", ") || "Unsupported"
                      : readonly
                        ? (value?.[row.id] ?? []).map(thinkingLevelLabel).join(", ") || "None"
                        : ""
                  }
                  fastSupported={Boolean(displayOffering?.model?.supports_fast_mode)}
                  fastEnabled={fastEnabled}
                  onFastModeChange={(next) =>
                    onFastModelsChange?.(
                      next
                        ? [...(fastModels ?? []), row.id]
                        : (fastModels ?? []).filter((id) => id !== row.id),
                    )
                  }
                  readonlyFastDisplay={
                    catalogReadOnly ? "Supported" : fastEnabled ? "Enabled" : "Disabled"
                  }
                  readonly={readonly}
                  catalogReadOnly={catalogReadOnly}
                  modelHref={modelHref}
                  disabled={disabled}
                >
                  {subscriptionFallbackModels != null &&
                  onSubscriptionFallbackModelsChange &&
                  rowProvider !== undefined &&
                  subscriptionFallbackRowProviders.has(rowProvider) ? (
                    <SubscriptionFallbackNode
                      subscriptionProvider={rowProvider}
                      fallback={subscriptionFallbackModels[row.id]}
                      onChange={(next) => {
                        const { [row.id]: _removed, ...rest } =
                          subscriptionFallbackModels;
                        onSubscriptionFallbackModelsChange(
                          next ? { ...rest, [row.id]: next } : rest,
                        );
                      }}
                      rows={rows}
                      rowsById={rowsById}
                      credentialEditing={credentialEditing}
                      groups={groups}
                      credentials={credentials ?? null}
                      credentialsError={credentialsError ?? null}
                      providerCredentialIds={providerCredentialIds ?? {}}
                      providerKeyModes={providerKeyModes ?? {}}
                      onProviderCredentialChange={onProviderCredentialChange}
                      onProviderKeyModeChange={onProviderKeyModeChange}
                      disabled={disabled}
                    />
                  ) : null}
                </ModelCard>
              );
            })}
          </div>
        ) : (
          <div className="border border-border bg-muted/20 px-4 py-6 text-center">
            <p className="text-sm font-medium">No Models Selected</p>
            <p className="mt-1 text-xs text-muted-foreground">
              Add models that this router can choose from.
            </p>
          </div>
        )}

        <DialogPrimitive.Root open={addOpen} onOpenChange={setAddOpen}>
          <DialogPrimitive.Portal>
            <DialogPrimitive.Overlay className={DIALOG_OVERLAY_CLASS} />
            <DialogPrimitive.Content className={cn(DIALOG_CONTENT_CLASS, "flex max-h-[85vh] max-w-2xl flex-col border border-border p-0 shadow-none")}>
              <div className="border-b border-border p-4 pr-12">
                <DialogPrimitive.Title className="text-base font-medium">Add Models</DialogPrimitive.Title>
                <DialogPrimitive.Description className="mt-1 text-sm text-muted-foreground">Select one or more models. New models start with their native provider.</DialogPrimitive.Description>
                <DialogPrimitive.Close className="absolute right-4 top-4 text-muted-foreground hover:text-foreground"><X className="h-4 w-4" /><span className="sr-only">Close</span></DialogPrimitive.Close>
              </div>
              <div className="border-b border-border p-4">
                <div className="relative">
                  <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                  <Input autoFocus type="search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search Models…" aria-label="Search Models" className="pl-9" />
                </div>
              </div>
              <div className="min-h-0 flex-1 overflow-y-auto p-4">
                {[...groupedAvailableRows].map(([group, groupRows]) => (
                  <section key={group} className="mb-5 last:mb-0">
                    <h3 className="mb-2 text-xs uppercase tracking-widest text-muted-foreground">{group}</h3>
                    <div className="divide-y divide-border border border-border">
                      {groupRows.map((row) => {
                        const isSelected = selected.has(row.id);
                        const pending = pendingModels.has(row.id);
                        const native = row.offerings[0]?.model;
                        return (
                          <label key={row.id} className={cn("flex items-center gap-3 px-3 py-2", isSelected ? "bg-muted/20 text-muted-foreground" : "cursor-pointer hover:bg-accent")}>
                            <Checkbox checked={isSelected || pending} disabled={isSelected} aria-label={`${isSelected ? "Already Selected" : pending ? "Deselect" : "Select"} ${row.displayName}`} onChange={() => setPendingModels((current) => {
                              const next = new Set(current);
                              if (next.has(row.id)) next.delete(row.id); else next.add(row.id);
                              return next;
                            })} />
                            <span className="min-w-0 flex-1">
                              <span className="block text-sm text-foreground">{row.displayName}</span>
                              <code className="block truncate text-xs text-muted-foreground">{row.id}</code>
                            </span>
                            <span className="text-right text-xs text-muted-foreground">
                              {isSelected ? "Already Selected" : native?.cost ? `${formatCost(native.cost.input)} · ${formatCost(native.cost.output)} /M` : ""}
                            </span>
                          </label>
                        );
                      })}
                    </div>
                  </section>
                ))}
                {!availableRows.length ? <div className="py-8 text-center text-sm text-muted-foreground">No models match this search.</div> : null}
              </div>
              <div className="flex items-center justify-between border-t border-border p-4">
                <span className="text-xs text-muted-foreground">{pendingModels.size} Selected</span>
                <div className="flex gap-2">
                  <Button type="button" variant="outline" size="sm" onClick={() => setAddOpen(false)}>Cancel</Button>
                  <Button type="button" size="sm" disabled={!pendingModels.size} onClick={addModels}>Add Selected Models</Button>
                </div>
              </div>
            </DialogPrimitive.Content>
          </DialogPrimitive.Portal>
        </DialogPrimitive.Root>

      </div>
    </TooltipProvider>
  );
}

// One model-card box, shared by enabled models and subscription fallbacks.
function ModelCard({
  row,
  offerings,
  offering,
  requestedProvider,
  unavailable,
  onProviderChange,
  onRemove,
  removeAriaLabel,
  removeTooltip,
  providerAriaSuffix = "",
  credentialLabelPrefix,
  credentialEditing,
  groups,
  credentials,
  credentialsError,
  providerCredentialIds,
  providerKeyModes,
  onProviderCredentialChange,
  onProviderKeyModeChange,
  thinkingLabel,
  thinkingSingle = false,
  selectedLevels,
  onLevelsChange,
  readonlyThinkingDisplay,
  fastSupported,
  fastEnabled,
  onFastModeChange,
  fastAriaSuffix = "",
  readonlyFastDisplay,
  readonly,
  catalogReadOnly,
  modelHref,
  leadingRow,
  children,
  disabled,
}: {
  row: CanonicalModelRow;
  // Offerings eligible for the execution-provider and credential controls; a
  // fallback excludes the exhausted subscription's own provider.
  offerings: readonly CanonicalModelOffering[];
  offering: CanonicalModelOffering | undefined;
  requestedProvider: string | undefined;
  unavailable: boolean;
  onProviderChange: (provider: string) => void;
  // Null hides the header action (read-only views).
  onRemove: (() => void) | null;
  removeAriaLabel: string;
  removeTooltip: string;
  providerAriaSuffix?: string;
  credentialLabelPrefix?: string;
  credentialEditing: boolean;
  groups: RouterModelGroup[];
  credentials: OrganizationCredential[] | null;
  credentialsError: string | null;
  providerCredentialIds: Record<string, string>;
  providerKeyModes: Record<string, ProviderKeyMode>;
  onProviderCredentialChange?: (provider: string, credentialId: string) => void;
  onProviderKeyModeChange?: (provider: string, mode: ProviderKeyMode) => void;
  thinkingLabel: string;
  // A fallback runs with exactly one thinking level; enabled models hold a set.
  thinkingSingle?: boolean;
  selectedLevels: ReasoningEffort[];
  onLevelsChange: (next: ReasoningEffort[]) => void;
  readonlyThinkingDisplay: string;
  fastSupported: boolean;
  fastEnabled: boolean;
  onFastModeChange?: (next: boolean) => void;
  fastAriaSuffix?: string;
  readonlyFastDisplay: string;
  readonly?: boolean;
  catalogReadOnly?: boolean;
  modelHref?: (modelId: string) => string;
  leadingRow?: ReactNode;
  children?: ReactNode;
  disabled?: boolean;
}) {
  const model = offering?.model;
  const displayedCost =
    fastEnabled && model?.fast_mode_cost ? model.fast_mode_cost : model?.cost;
  const supportedLevels = THINKING_LEVEL_OPTIONS.filter((level) =>
    model?.supported_thinking_levels == null ||
    model.supported_thinking_levels.includes(level.value),
  );
  return (
    <div className="border border-border bg-card">
      <div className="flex items-start justify-between gap-4 px-3 pt-3 sm:px-4 sm:pt-4">
        <div className="min-w-0">
          {readonly && modelHref ? (
            <a href={modelHref(row.id)} className="hover:text-brand">
              <span className="block text-sm font-medium">{row.displayName}</span>
              <code className="block truncate text-xs text-muted-foreground">{row.id}</code>
            </a>
          ) : (
            <>
              <span className="block text-sm font-medium">{row.displayName}</span>
              <code className="block truncate text-xs text-muted-foreground">{row.id}</code>
            </>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-3">
          {displayedCost ? (
            <Tooltip>
              <TooltipTrigger asChild>
                <button
                  type="button"
                  aria-label={`Pricing Details for ${row.displayName}`}
                  className="inline-flex h-7 cursor-help items-center border border-border px-2 text-[11px] text-muted-foreground transition-colors hover:border-brand/40 hover:bg-brand/10 hover:text-brand focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                >
                  {formatCost(displayedCost.input)}<span className="mx-1 text-muted-foreground/60">·</span>{formatCost(displayedCost.output)}<span className="ml-1 text-muted-foreground/60">/M</span>
                </button>
              </TooltipTrigger>
              <TooltipContent className="rounded-none shadow-none">
                Cached Input: {displayedCost.cached_input == null ? "Input Rate" : `${formatCost(displayedCost.cached_input)} /M`}
                <span className="block">Base rates shown. Long-context surcharges require Allow Long Context in Advanced Settings.</span>
              </TooltipContent>
            </Tooltip>
          ) : null}
          {readonly || !onRemove ? null : (
            <Tooltip>
              <TooltipTrigger asChild>
                <button
                  type="button"
                  aria-label={removeAriaLabel}
                  className="inline-flex h-7 w-7 items-center justify-center border border-transparent text-muted-foreground transition-colors hover:border-destructive/50 hover:bg-destructive/10 hover:text-destructive focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-50"
                  onClick={onRemove}
                  disabled={disabled}
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </TooltipTrigger>
              <TooltipContent className="rounded-none shadow-none">{removeTooltip}</TooltipContent>
            </Tooltip>
          )}
        </div>
      </div>

      {unavailable ? (
        <div className="mx-3 mt-3 border border-destructive/50 bg-destructive/10 p-2 text-xs text-destructive-foreground sm:mx-4">
          {offerings.length
            ? <>Saved provider “{requestedProvider}” is unavailable. Choose an available provider below to repair this model.</>
            : <>This saved model is no longer available in the catalog. {readonly ? "Its saved configuration is shown for reference." : "Remove it or add a currently available model."}</>}
        </div>
      ) : null}

      <div className={cn("mt-3 border-t border-border px-3 text-xs sm:px-4", !children && "pb-1")}>
        {leadingRow}

        {credentialEditing && offering && onProviderCredentialChange && onProviderKeyModeChange ? (
          <ModelCredentialSourceRows
            row={{ ...row, offerings: [...offerings] }}
            currentProvider={offering.model.provider}
            providerUnavailable={unavailable}
            groups={groups}
            credentials={credentials}
            credentialsError={credentialsError}
            providerCredentialIds={providerCredentialIds}
            providerKeyModes={providerKeyModes}
            onProviderChange={onProviderChange}
            onProviderCredentialChange={onProviderCredentialChange}
            onProviderKeyModeChange={onProviderKeyModeChange}
            labelPrefix={credentialLabelPrefix}
            disabled={disabled}
          />
        ) : null}

        {!credentialEditing ? (
          <ControlGroup label="Execution Provider">
            {readonly || (!unavailable && offerings.length === 1) ? (
              <span className="text-foreground">{unavailable ? `Unavailable: ${requestedProvider ?? "Model"}` : offering?.providerLabel}</span>
            ) : offerings.length ? (
              <SegmentedControl ariaLabel={`Provider for ${row.displayName}${providerAriaSuffix}`}>
                {offerings.map((item) => (
                  <SegmentButton key={item.model.provider} selected={offering?.model.provider === item.model.provider} onClick={() => onProviderChange(item.model.provider)} disabled={disabled}>
                    {item.providerLabel}
                  </SegmentButton>
                ))}
              </SegmentedControl>
            ) : (
              <span className="text-foreground">Unavailable: {requestedProvider ?? "Model"}</span>
            )}
          </ControlGroup>
        ) : null}

        <ControlGroup label="Thinking">
          {catalogReadOnly || readonly || !model ? (
            <span className="text-foreground">{readonlyThinkingDisplay || "Unsupported"}</span>
          ) : (
            <SegmentedControl ariaLabel={thinkingLabel}>
              {supportedLevels.map((level) => {
                const active = selectedLevels.includes(level.value);
                return (
                  <SegmentButton key={level.value} selected={active} disabled={disabled} onClick={() => {
                    if (thinkingSingle) {
                      onLevelsChange([level.value]);
                      return;
                    }
                    const current = new Set(selectedLevels);
                    if (active) current.delete(level.value); else current.add(level.value);
                    if (!current.size) return;
                    onLevelsChange(THINKING_LEVEL_OPTIONS.map((item) => item.value).filter((item) => current.has(item)));
                  }}>{level.label}</SegmentButton>
                );
              })}
            </SegmentedControl>
          )}
        </ControlGroup>

        {fastSupported ? (
          <ControlGroup label="Fast Mode">
            {readonly ? <span className="text-foreground">{readonlyFastDisplay}</span> : (
              <label className="flex items-center gap-2 text-foreground">
                <Checkbox checked={fastEnabled} onChange={() => onFastModeChange?.(!fastEnabled)} disabled={disabled} aria-label={`${fastEnabled ? "Disable" : "Enable"} Fast Mode for ${row.displayName}${fastAriaSuffix}`} />
                Enabled
              </label>
            )}
          </ControlGroup>
        ) : null}

      </div>
      {children}
    </div>
  );
}

// A collapsible tree node under a model card: the replacement served for this
// model while its provider subscription is exhausted, rendered as a full model card
// with its own provider, credential, one thinking level, and Fast Mode.
function SubscriptionFallbackNode({
  subscriptionProvider,
  fallback,
  onChange,
  rows,
  rowsById,
  credentialEditing,
  groups,
  credentials,
  credentialsError,
  providerCredentialIds,
  providerKeyModes,
  onProviderCredentialChange,
  onProviderKeyModeChange,
  disabled,
}: {
  subscriptionProvider: string;
  fallback: SubscriptionFallbackModel | undefined;
  onChange: (next: SubscriptionFallbackModel | null) => void;
  rows: readonly CanonicalModelRow[];
  rowsById: Map<string, CanonicalModelRow>;
  credentialEditing: boolean;
  groups: RouterModelGroup[];
  credentials: OrganizationCredential[] | null;
  credentialsError: string | null;
  providerCredentialIds: Record<string, string>;
  providerKeyModes: Record<string, ProviderKeyMode>;
  onProviderCredentialChange?: (provider: string, credentialId: string) => void;
  onProviderKeyModeChange?: (provider: string, mode: ProviderKeyMode) => void;
  disabled?: boolean;
}) {
  const providerName = providerLabel(subscriptionProvider);
  const fallbackRow = fallback ? rowsById.get(fallback.model) : undefined;
  const offering = subscriptionFallbackOffering(fallbackRow, fallback);
  // Offerings served by the exhausted subscription's own provider cannot
  // stand in for it.
  const eligibleOfferings = (row: CanonicalModelRow) =>
    row.offerings.filter((item) => item.model.provider !== subscriptionProvider);
  const options = rows.filter((row) => {
    const eligible = eligibleOfferings(row);
    if (!eligible.length) return false;
    return !row.deprecated || row.id === fallback?.model;
  });
  const picker = (
    <ControlGroup label="Fallback Model">
      <div className="flex min-w-0 items-center justify-end gap-1">
        <DropdownSelect
          value={fallback?.model ?? ""}
          onValueChange={(modelId) => {
            const row = rowsById.get(modelId);
            const next = row ? eligibleOfferings(row)[0] : undefined;
            if (row && next) onChange(subscriptionFallbackFor(row, next, fallback));
          }}
          options={options.map((row) => ({
            value: row.id,
            label: row.displayName,
          }))}
          ariaLabel={`${providerName} Subscription Fallback Model`}
          placeholder="No Fallback Model"
          disabled={disabled || options.length === 0}
          className="h-8 min-w-[14rem] text-xs"
          contentClassName="min-w-[24rem]"
        />
      </div>
    </ControlGroup>
  );

  return (
    <details className="group/fallback border-t border-border text-xs">
      <summary className="flex min-h-10 cursor-pointer list-none items-center justify-between gap-4 px-3 leading-none hover:bg-accent sm:px-4 [&::-webkit-details-marker]:hidden [&::marker]:content-none">
        <span className="inline-flex items-center gap-1.5 uppercase tracking-widest text-muted-foreground">
          <ChevronDown className="h-3.5 w-3.5 shrink-0 transition-transform group-open/fallback:rotate-180" aria-hidden="true" />
          When {providerName} Is Exhausted
          <Tooltip>
            <TooltipTrigger asChild>
              <span
                tabIndex={0}
                aria-label={`${providerName} Subscription Fallback Help`}
                className="inline-flex h-3.5 w-3.5 shrink-0 cursor-help items-center justify-center text-muted-foreground hover:text-foreground"
                onClick={(event) => event.preventDefault()}
              >
                <CircleHelp className="h-3 w-3" aria-hidden="true" />
              </span>
            </TooltipTrigger>
            <TooltipContent side="top" className="max-w-xs rounded-none shadow-none">
              Replaces this model on the router&apos;s credential while the{" "}
              {providerName} subscription waits out its usage-limit reset.
              It must run on a different provider and need not already be
              enabled. Leave empty to drop this model while the subscription
              is exhausted.
            </TooltipContent>
          </Tooltip>
        </span>
        <span className={cn("min-w-0 truncate", fallback?.model ? "text-foreground" : "text-muted-foreground")}>
          {fallbackRow?.displayName ?? "No Fallback Model"}
          {fallbackRow && fallback?.thinking_level ? (
            <span className="ml-2 text-muted-foreground">
              {thinkingLevelLabel(fallback.thinking_level)}
              {fallback.fast_mode ? " · Fast" : ""}
            </span>
          ) : null}
        </span>
      </summary>
      <div className="border-t border-border px-3 py-3 sm:px-4">
        {fallback && fallbackRow && offering ? (
          <ModelCard
            row={fallbackRow}
            offerings={eligibleOfferings(fallbackRow)}
            offering={offering}
            requestedProvider={fallback.provider ?? undefined}
            unavailable={false}
            onProviderChange={(provider) => {
              const next = eligibleOfferings(fallbackRow).find(
                (item) => item.model.provider === provider,
              );
              if (next) onChange(subscriptionFallbackFor(fallbackRow, next, fallback));
            }}
            onRemove={() => onChange(null)}
            removeAriaLabel={`Clear ${providerName} Subscription Fallback Model`}
            removeTooltip="Clear Fallback"
            providerAriaSuffix=" Fallback"
            credentialEditing={credentialEditing}
            credentialLabelPrefix="Fallback"
            groups={groups}
            credentials={credentials}
            credentialsError={credentialsError}
            providerCredentialIds={providerCredentialIds}
            providerKeyModes={providerKeyModes}
            onProviderCredentialChange={onProviderCredentialChange}
            onProviderKeyModeChange={onProviderKeyModeChange}
            thinkingLabel={`Thinking Level for ${fallbackRow.displayName} Fallback`}
            thinkingSingle
            selectedLevels={fallback.thinking_level ? [fallback.thinking_level] : []}
            onLevelsChange={(levels) =>
              onChange({ ...fallback, thinking_level: levels[0] ?? null })
            }
            readonlyThinkingDisplay=""
            fastSupported={Boolean(offering.model?.supports_fast_mode)}
            fastEnabled={fallback.fast_mode}
            onFastModeChange={(next) => onChange({ ...fallback, fast_mode: next })}
            fastAriaSuffix=" Fallback"
            readonlyFastDisplay=""
            readonly={false}
            catalogReadOnly={false}
            disabled={disabled}
            leadingRow={picker}
          />
        ) : picker}
      </div>
    </details>
  );
}

function ModelCredentialSourceRows({
  row,
  currentProvider,
  providerUnavailable,
  groups,
  credentials,
  credentialsError,
  providerCredentialIds,
  providerKeyModes,
  onProviderChange,
  onProviderCredentialChange,
  onProviderKeyModeChange,
  labelPrefix,
  disabled,
}: {
  row: CanonicalModelRow;
  currentProvider: string;
  providerUnavailable: boolean;
  groups: RouterModelGroup[];
  credentials: OrganizationCredential[] | null;
  credentialsError: string | null;
  providerCredentialIds: Record<string, string>;
  providerKeyModes: Record<string, ProviderKeyMode>;
  onProviderChange: (provider: string) => void;
  onProviderCredentialChange: (provider: string, credentialId: string) => void;
  onProviderKeyModeChange: (provider: string, mode: ProviderKeyMode) => void;
  labelPrefix?: string;
  disabled?: boolean;
}) {
  const label = (name: string) => (labelPrefix ? `${labelPrefix} ${name}` : name);
  const providers = new Map(
    row.offerings.map((offering) => [
      offering.model.provider,
      offering.providerLabel,
    ]),
  );
  const currentCatalogCredentialId = providerCredentialId(
    currentProvider,
    groups,
    [row.id],
  );
  const mode =
    currentCatalogCredentialId || providerKeyModes[currentProvider] !== "managed"
      ? "existing"
      : "managed";
  const managedOffering =
    row.offerings.find(
      (offering) =>
        offering.model.provider === currentProvider &&
        offering.model.supports_managed_key,
    ) ?? row.offerings.find((offering) => offering.model.supports_managed_key);
  const savedCredentials = (credentials ?? []).filter(
    (credential) =>
      credential.credential_scope === "organization" &&
      credential.credential_kind === "secret" &&
      credential.provider !== null &&
      providers.has(credential.provider) &&
      (credential.provider === "amazon-bedrock" ||
        credential.provider === "azure" ||
        credential.auth_scheme === "api_key"),
  );
  const catalogCredentials = row.offerings.flatMap((offering) => {
    const credentialId = providerCredentialId(
      offering.model.provider,
      groups,
      [row.id],
    );
    return credentialId
      ? [{
          value: `catalog:${offering.model.provider}`,
          label:
            providers.size > 1
              ? `${credentialId} · ${offering.providerLabel}`
              : credentialId,
          provider: offering.model.provider,
        }]
      : [];
  });
  const savedOptions: Array<{
    value: string;
    label: string;
    provider: string;
    credentialId?: string;
  }> = [
    ...savedCredentials.map((credential) => ({
      value: `credential:${credential.id}`,
      label:
        providers.size > 1
          ? `${credential.label || credential.name} · ${providers.get(credential.provider!)}`
          : credential.label || credential.name,
      provider: credential.provider!,
      credentialId: credential.id,
    })),
    ...catalogCredentials,
  ];
  const currentValue = providerUnavailable
    ? ""
    : currentCatalogCredentialId
      ? `catalog:${currentProvider}`
      : providerCredentialIds[currentProvider]
        ? `credential:${providerCredentialIds[currentProvider]}`
        : "";

  const selectManaged = () => {
    if (!managedOffering) return;
    onProviderChange(managedOffering.model.provider);
    onProviderKeyModeChange(managedOffering.model.provider, "managed");
  };

  const selectSaved = (value: string) => {
    const selection = savedOptions.find((option) => option.value === value);
    if (!selection) return;
    onProviderChange(selection.provider);
    onProviderKeyModeChange(selection.provider, "existing");
    if (selection.credentialId) {
      onProviderCredentialChange(selection.provider, selection.credentialId);
    }
  };

  return (
    <>
      <ControlGroup label={label("Credential Source")}>
        <SegmentedControl ariaLabel={`${row.displayName} Credential Source`}>
          <SegmentButton
            selected={mode === "managed"}
            onClick={selectManaged}
            disabled={disabled || !managedOffering}
          >
            Managed
          </SegmentButton>
          <SegmentButton
            selected={mode === "existing"}
            onClick={() => onProviderKeyModeChange(currentProvider, "existing")}
            disabled={disabled}
          >
            Saved
          </SegmentButton>
        </SegmentedControl>
      </ControlGroup>

      {mode === "existing" ? (
        <ControlGroup label={label("Saved Credential")}>
          <div className="w-64 max-w-full sm:w-96">
            <div className="flex items-center gap-1.5">
              <DropdownSelect
                value={currentValue}
                onValueChange={selectSaved}
                options={savedOptions}
                placeholder={
                  credentials === null && catalogCredentials.length === 0
                    ? "Loading Credentials…"
                    : savedOptions.length > 0
                      ? "Choose Credential"
                      : "No Saved Credentials"
                }
                ariaLabel={`${row.displayName} Saved Credential`}
                disabled={disabled || savedOptions.length === 0}
                className="h-8 min-w-0 flex-1 justify-between px-2 font-mono text-xs"
              />
              {savedOptions.length === 0 && credentials !== null && !credentialsError ? (
                <Link
                  to="/credentials"
                  aria-label="Add Credential"
                  title="Add Credential"
                  className="flex size-8 shrink-0 items-center justify-center border border-border text-brand transition-colors hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                >
                  <Plus className="size-3.5" aria-hidden="true" />
                </Link>
              ) : null}
            </div>
            {credentialsError ? (
              <p className="mt-1.5 text-xs text-destructive" role="alert">
                Credentials could not be loaded.
              </p>
            ) : null}
          </div>
        </ControlGroup>
      ) : null}
    </>
  );
}

function ControlGroup({ label, children }: { label: string; children: ReactNode }) {
  return <div className="flex min-h-10 items-center justify-between gap-4 border-b border-border py-1.5 last:border-b-0"><span className="uppercase tracking-widest text-muted-foreground">{label}</span><div className="flex min-w-0 items-center justify-end">{children}</div></div>;
}

function SegmentedControl({ children, ariaLabel }: { children: ReactNode; ariaLabel: string }) {
  return <div className="inline-flex border border-border divide-x divide-border" role="group" aria-label={ariaLabel}>{children}</div>;
}

function SegmentButton({ selected, children, ...props }: ButtonHTMLAttributes<HTMLButtonElement> & { selected: boolean }) {
  return <button type="button" aria-pressed={selected} className={cn("px-2.5 py-1 transition-colors", selected ? "bg-foreground/10 text-foreground" : "text-muted-foreground hover:bg-accent hover:text-foreground")} {...props}>{children}</button>;
}

function missingCatalogRow(modelId: string): CanonicalModelRow {
  return {
    id: modelId,
    displayName: modelId.split("/").at(-1) ?? modelId,
    deprecated: false,
    offerings: [],
  };
}
