import { useMemo, useState, type ButtonHTMLAttributes, type ReactNode } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { CircleHelp, Plus, Search, Trash2, X } from "lucide-react";
import { Link } from "react-router-dom";

import { HelpTooltip } from "@/components/EvalFormSections";
import { SubscriptionLogo } from "@/components/SubscriptionLogo";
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
} from "@/lib/auth";
import {
  modelPlanProviders,
  SUBSCRIPTION_MODEL_PROVIDERS,
  SUBSCRIPTION_ONLY_PROVIDERS,
  type ProviderKeyMode,
} from "@/lib/routerProviderCredentials";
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
import { cn } from "@/lib/utils";
import { formatCost, providerCredentialId } from "@/routes/routerModels";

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
  subscriptionProviders,
  connectedSubscriptionProviders,
  onProviderSubscriptionChange,
  apiFallbackModels,
  onApiFallbackModelChange,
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
  subscriptionProviders?: string[];
  connectedSubscriptionProviders?: Set<string> | null;
  onProviderSubscriptionChange?: (provider: string, enabled: boolean) => void;
  apiFallbackModels?: string[];
  onApiFallbackModelChange?: (model: string, enabled: boolean) => void;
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

  const applyState = (next: ProviderSelectionState) => {
    onChange?.(next.modelThinkingLevels);
    onModelProvidersChange?.(next.modelProviders);
    onFastModelsChange?.(next.fastModels);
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

        {notice ? <div role="status" className="rounded-md border border-brand/40 bg-brand/10 px-3 py-2 text-xs text-brand">{notice}</div> : null}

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
                onProviderKeyModeChange !== undefined &&
                onProviderSubscriptionChange !== undefined;
              const apiFallbackEnabled = (apiFallbackModels ?? []).includes(row.id);
              return (
                <ModelCard
                  key={row.id}
                  row={row}
                  offering={displayOffering}
                  requestedProvider={requestedProvider}
                  unavailable={unavailable}
                  onProviderChange={(provider) => switchProvider(row, provider)}
                  onRemove={readonly ? null : () => applyState(deselectCanonicalModel(state, row.id))}
                  credentialEditing={credentialEditing}
                  groups={groups}
                  credentials={credentials ?? null}
                  credentialsError={credentialsError ?? null}
                  providerCredentialIds={providerCredentialIds ?? {}}
                  providerKeyModes={providerKeyModes ?? {}}
                  subscriptionProviders={subscriptionProviders ?? []}
                  connectedSubscriptionProviders={connectedSubscriptionProviders ?? null}
                  onProviderCredentialChange={onProviderCredentialChange}
                  onProviderKeyModeChange={onProviderKeyModeChange}
                  onProviderSubscriptionChange={onProviderSubscriptionChange}
                  apiFallbackEnabled={
                    !readonly &&
                    onApiFallbackModelChange !== undefined &&
                    !unavailable &&
                    rowProvider !== undefined &&
                    (subscriptionProviders ?? []).includes(rowProvider)
                      ? apiFallbackEnabled
                      : null
                  }
                  onApiFallbackChange={(next) => onApiFallbackModelChange?.(row.id, next)}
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
                />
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
            <DialogPrimitive.Content aria-describedby={undefined} className={cn(DIALOG_CONTENT_CLASS, "flex max-h-[85vh] max-w-2xl flex-col overflow-hidden p-0")}>
              <div className="flex items-center justify-between gap-4 border-b border-border p-4">
                <div className="inline-flex items-center gap-1.5">
                  <DialogPrimitive.Title className="text-base font-medium">Add Models</DialogPrimitive.Title>
                  <HelpTooltip label="About Add Models">Select one or more models. New models start with their native provider.</HelpTooltip>
                </div>
                <DialogPrimitive.Close className="-my-1 -mr-2 inline-flex size-8 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"><X className="h-4 w-4" /><span className="sr-only">Close</span></DialogPrimitive.Close>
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
                    <h3 className="mb-2 text-xs text-faint">{group}</h3>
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

function ModelCard({
  row,
  offering,
  requestedProvider,
  unavailable,
  onProviderChange,
  onRemove,
  credentialEditing,
  groups,
  credentials,
  credentialsError,
  providerCredentialIds,
  providerKeyModes,
  subscriptionProviders,
  connectedSubscriptionProviders,
  onProviderCredentialChange,
  onProviderKeyModeChange,
  onProviderSubscriptionChange,
  apiFallbackEnabled,
  onApiFallbackChange,
  thinkingLabel,
  selectedLevels,
  onLevelsChange,
  readonlyThinkingDisplay,
  fastSupported,
  fastEnabled,
  onFastModeChange,
  readonlyFastDisplay,
  readonly,
  catalogReadOnly,
  modelHref,
  disabled,
}: {
  row: CanonicalModelRow;
  offering: CanonicalModelOffering | undefined;
  requestedProvider: string | undefined;
  unavailable: boolean;
  onProviderChange: (provider: string) => void;
  // Null hides the header action (read-only views).
  onRemove: (() => void) | null;
  credentialEditing: boolean;
  groups: RouterModelGroup[];
  credentials: OrganizationCredential[] | null;
  credentialsError: string | null;
  providerCredentialIds: Record<string, string>;
  providerKeyModes: Record<string, ProviderKeyMode>;
  subscriptionProviders: string[];
  connectedSubscriptionProviders: Set<string> | null;
  onProviderCredentialChange?: (provider: string, credentialId: string) => void;
  onProviderKeyModeChange?: (provider: string, mode: ProviderKeyMode) => void;
  onProviderSubscriptionChange?: (provider: string, enabled: boolean) => void;
  // Null hides None: only models on a subscription provider choose to fall back.
  apiFallbackEnabled: boolean | null;
  onApiFallbackChange: (next: boolean) => void;
  thinkingLabel: string;
  selectedLevels: ReasoningEffort[];
  onLevelsChange: (next: ReasoningEffort[]) => void;
  readonlyThinkingDisplay: string;
  fastSupported: boolean;
  fastEnabled: boolean;
  onFastModeChange?: (next: boolean) => void;
  readonlyFastDisplay: string;
  readonly?: boolean;
  catalogReadOnly?: boolean;
  modelHref?: (modelId: string) => string;
  disabled?: boolean;
}) {
  const offerings = row.offerings;
  const model = offering?.model;
  const displayedCost =
    fastEnabled && model?.fast_mode_cost ? model.fast_mode_cost : model?.cost;
  const supportedLevels = THINKING_LEVEL_OPTIONS.filter((level) =>
    model?.supported_thinking_levels == null ||
    model.supported_thinking_levels.includes(level.value),
  );
  return (
    <div className="border border-border bg-card">
      <div className="flex items-center justify-between gap-4 px-3 py-3 sm:px-4">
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
                  className="inline-flex h-7 cursor-help items-center rounded-md border border-border px-2 text-xs tabular-nums text-muted-foreground transition-colors hover:border-brand/40 hover:bg-brand/10 hover:text-brand focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                >
                  {formatCost(displayedCost.input)}<span className="mx-1 text-muted-foreground/60">·</span>{formatCost(displayedCost.output)}<span className="ml-1 text-muted-foreground/60">/M</span>
                </button>
              </TooltipTrigger>
              <TooltipContent>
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
                  aria-label={`Remove ${row.displayName}`}
                  className="inline-flex h-7 w-7 items-center justify-center rounded-md border border-transparent text-muted-foreground transition-colors hover:border-destructive/50 hover:bg-destructive/10 hover:text-destructive focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-50"
                  onClick={onRemove}
                  disabled={disabled}
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </TooltipTrigger>
              <TooltipContent>Remove Model</TooltipContent>
            </Tooltip>
          )}
        </div>
      </div>

      {unavailable ? (
        <div className="mx-3 mb-3 rounded-md border border-destructive/50 bg-destructive/10 p-2 text-xs text-destructive-foreground sm:mx-4">
          {offerings.length
            ? <>Saved provider “{requestedProvider}” is unavailable. Choose an available provider below to repair this model.</>
            : <>This saved model is no longer available in the catalog. {readonly ? "Its saved configuration is shown for reference." : "Remove it or add a currently available model."}</>}
        </div>
      ) : null}

      <div className="border-t border-border px-3 text-xs sm:px-4">
        {credentialEditing && offering && onProviderCredentialChange && onProviderKeyModeChange && onProviderSubscriptionChange ? (
          <ModelCredentialSourceRows
            row={row}
            currentProvider={offering.model.provider}
            providerUnavailable={unavailable}
            groups={groups}
            credentials={credentials}
            credentialsError={credentialsError}
            providerCredentialIds={providerCredentialIds}
            providerKeyModes={providerKeyModes}
            subscriptionProviders={subscriptionProviders}
            connectedSubscriptionProviders={connectedSubscriptionProviders}
            onProviderChange={onProviderChange}
            onProviderCredentialChange={onProviderCredentialChange}
            onProviderKeyModeChange={onProviderKeyModeChange}
            onProviderSubscriptionChange={onProviderSubscriptionChange}
            apiFallbackEnabled={apiFallbackEnabled}
            onApiFallbackChange={onApiFallbackChange}
            disabled={disabled}
          />
        ) : null}

        {!credentialEditing ? (
          <ControlGroup label="Execution Provider">
            {readonly || (!unavailable && offerings.length === 1) ? (
              <span className="text-foreground">{unavailable ? `Unavailable: ${requestedProvider ?? "Model"}` : offering?.providerLabel}</span>
            ) : offerings.length ? (
              <SegmentedControl ariaLabel={`Provider for ${row.displayName}`}>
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
                <Checkbox checked={fastEnabled} onChange={() => onFastModeChange?.(!fastEnabled)} disabled={disabled} aria-label={`${fastEnabled ? "Disable" : "Enable"} Fast Mode for ${row.displayName}`} />
                Enabled
              </label>
            )}
          </ControlGroup>
        ) : null}

      </div>
    </div>
  );
}

type SavedCredentialOption = {
  value: string;
  label: string;
  provider: string;
  credentialId?: string;
};

// The provider's credential: the attributed user's plans that offer the model,
// a saved credential, or a Dari-managed key. Subscription keeps the provider's
// API credential behind the plans for models with API fallback.
function ModelCredentialSourceRows({
  row,
  currentProvider,
  providerUnavailable,
  groups,
  credentials,
  credentialsError,
  providerCredentialIds,
  providerKeyModes,
  subscriptionProviders,
  connectedSubscriptionProviders,
  onProviderChange,
  onProviderCredentialChange,
  onProviderKeyModeChange,
  onProviderSubscriptionChange,
  apiFallbackEnabled,
  onApiFallbackChange,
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
  subscriptionProviders: string[];
  connectedSubscriptionProviders: Set<string> | null;
  onProviderChange: (provider: string) => void;
  onProviderCredentialChange: (provider: string, credentialId: string) => void;
  onProviderKeyModeChange: (provider: string, mode: ProviderKeyMode) => void;
  onProviderSubscriptionChange: (provider: string, enabled: boolean) => void;
  // Null hides None: the model always falls back on the API credential.
  apiFallbackEnabled: boolean | null;
  onApiFallbackChange: (next: boolean) => void;
  disabled?: boolean;
}) {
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
  const planProviders = providerUnavailable
    ? []
    : modelPlanProviders(row.id, groups);
  const subscribed =
    planProviders.length > 0 && subscriptionProviders.includes(currentProvider);
  const apiMode =
    currentCatalogCredentialId || providerKeyModes[currentProvider] !== "managed"
      ? "existing"
      : "managed";
  const mode = subscribed ? "subscription" : apiMode;
  const managedOffering =
    row.offerings.find(
      (offering) =>
        offering.model.provider === currentProvider &&
        offering.model.supports_managed_key,
    ) ?? row.offerings.find((offering) => offering.model.supports_managed_key);
  const currentSupportsManaged = row.offerings.some(
    (offering) =>
      offering.model.provider === currentProvider &&
      offering.model.supports_managed_key,
  );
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
  const savedOptions: SavedCredentialOption[] = [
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

  // Subscription keeps the model on its provider: the plans go first.
  const selectSubscription = () => {
    onProviderSubscriptionChange(currentProvider, true);
  };

  const selectManaged = () => {
    if (!managedOffering) return;
    onProviderChange(managedOffering.model.provider);
    onProviderSubscriptionChange(managedOffering.model.provider, false);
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

  const savedCredentialPicker = (options: SavedCredentialOption[]) => (
    <ControlGroup label="Saved Credential">
      <div className="w-64 max-w-full sm:w-96">
        <div className="flex items-center gap-1.5">
          <DropdownSelect
            value={currentValue}
            onValueChange={selectSaved}
            options={options}
            placeholder={
              credentials === null && catalogCredentials.length === 0
                ? "Loading Credentials…"
                : options.length > 0
                  ? "Choose Credential"
                  : "No Saved Credentials"
            }
            ariaLabel={`${row.displayName} Saved Credential`}
            disabled={disabled || options.length === 0}
            className="h-8 min-w-0 flex-1 justify-between px-2.5 text-[13px] font-normal"
          />
          {options.length === 0 && credentials !== null && !credentialsError ? (
            <Link
              to="/credentials"
              aria-label="Add Credential"
              title="Add Credential"
              className="flex size-8 shrink-0 items-center justify-center rounded-md border border-input text-muted-foreground transition-colors hover:border-foreground/40 hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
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
  );

  // A subscription-only plan has no API credential to save, manage, or fall back to, so
  // Saved moves the model to another provider's offering.
  const subscriptionOnly = SUBSCRIPTION_ONLY_PROVIDERS.has(currentProvider);
  const keyedOffering = subscriptionOnly
    ? row.offerings.find((offering) => !SUBSCRIPTION_ONLY_PROVIDERS.has(offering.model.provider))
    : undefined;

  return (
    <>
      <ControlGroup label="Credential Source">
        <SegmentedControl ariaLabel={`${row.displayName} Credential Source`}>
          {planProviders.length ? (
            <SegmentButton
              selected={mode === "subscription"}
              onClick={selectSubscription}
              disabled={disabled}
            >
              Subscription
            </SegmentButton>
          ) : null}
          <SegmentButton
            selected={mode === "existing"}
            onClick={() => {
              const provider = keyedOffering?.model.provider ?? currentProvider;
              if (provider !== currentProvider) onProviderChange(provider);
              onProviderSubscriptionChange(provider, false);
              onProviderKeyModeChange(provider, "existing");
            }}
            disabled={disabled || (subscriptionOnly && !keyedOffering)}
          >
            Saved
          </SegmentButton>
          <SegmentButton
            selected={mode === "managed"}
            onClick={selectManaged}
            disabled={disabled || !managedOffering}
          >
            Managed
          </SegmentButton>
        </SegmentedControl>
      </ControlGroup>

      {mode === "existing" ? savedCredentialPicker(savedOptions) : null}

      {subscribed ? (
        <>
          <ControlGroup
            label={
              <span className="inline-flex items-center gap-1.5">
                Plans
                <HelpTooltip label={`Plans Help for ${row.displayName}`} compact>
                  Requests use the attributed user's plans in this order
                  {subscriptionOnly
                    ? ". Users without one skip this model."
                    : ", then the API fallback."}
                  {planProviders.includes("anthropic")
                    ? " Claude Code plans only serve Claude Code."
                    : ""}
                  {planProviders.includes("meta")
                    ? " Muse Code plans only serve Muse Code."
                    : ""}
                </HelpTooltip>
              </span>
            }
          >
            <ol
              aria-label={`${row.displayName} Plans`}
              className="flex flex-wrap items-center justify-end gap-x-3 gap-y-1 text-foreground"
            >
              {planProviders.map((provider) => {
                const plan = SUBSCRIPTION_MODEL_PROVIDERS[provider]!;
                return (
                  <li key={provider} className="inline-flex items-center gap-1.5">
                    <SubscriptionLogo
                      provider={plan.oauthProvider}
                      className="size-3.5 text-muted-foreground"
                    />
                    {plan.title}
                  </li>
                );
              })}
            </ol>
          </ControlGroup>
          {connectedSubscriptionProviders !== null &&
          !planProviders.some((provider) =>
            connectedSubscriptionProviders.has(provider),
          ) ? (
            <p className="border-b border-border py-2 text-muted-foreground">
              You have no plan connected that serves this model.{" "}
              <Link to="/credentials" className="text-foreground underline underline-offset-2">
                Connect one in Subscriptions & Keys
              </Link>
              .
            </p>
          ) : null}
          {subscriptionOnly ? null : (
          <>
          <ControlGroup
            label={
              <span className="inline-flex items-center gap-1.5">
                API Fallback
                <Tooltip>
                  <TooltipTrigger asChild>
                    <span
                      tabIndex={0}
                      aria-label={`API Fallback Help for ${row.displayName}`}
                      className="inline-flex h-3.5 w-3.5 shrink-0 cursor-help items-center justify-center text-muted-foreground hover:text-foreground"
                    >
                      <CircleHelp className="h-3 w-3" aria-hidden="true" />
                    </span>
                  </TooltipTrigger>
                  <TooltipContent side="top" className="max-w-xs">
                    When no plan can serve a request, this model runs on the
                    chosen API credential. With None it pauses until a plan is
                    back.
                  </TooltipContent>
                </Tooltip>
              </span>
            }
          >
            <SegmentedControl ariaLabel={`${row.displayName} API Fallback`}>
              {apiFallbackEnabled !== null ? (
                <SegmentButton
                  selected={!apiFallbackEnabled}
                  onClick={() => {
                    // A saved key left unchosen would keep blocking save.
                    if (apiMode === "existing" && !currentValue && currentSupportsManaged) {
                      onProviderKeyModeChange(currentProvider, "managed");
                    }
                    onApiFallbackChange(false);
                  }}
                  disabled={disabled}
                >
                  None
                </SegmentButton>
              ) : null}
              <SegmentButton
                selected={apiFallbackEnabled !== false && apiMode === "managed"}
                onClick={() => {
                  onProviderKeyModeChange(currentProvider, "managed");
                  if (apiFallbackEnabled === false) onApiFallbackChange(true);
                }}
                disabled={disabled || !currentSupportsManaged}
              >
                Managed
              </SegmentButton>
              <SegmentButton
                selected={apiFallbackEnabled !== false && apiMode === "existing"}
                onClick={() => {
                  onProviderKeyModeChange(currentProvider, "existing");
                  if (apiFallbackEnabled === false) onApiFallbackChange(true);
                }}
                disabled={disabled}
              >
                Saved
              </SegmentButton>
            </SegmentedControl>
          </ControlGroup>
          {/* Other clients still use this credential, so a saved key that is
              required but unchosen stays visible even with None. */}
          {apiMode === "existing" && (apiFallbackEnabled !== false || !currentValue)
            ? savedCredentialPicker(
                savedOptions.filter((option) => option.provider === currentProvider),
              )
            : null}
          </>
          )}
        </>
      ) : null}
    </>
  );
}

function ControlGroup({ label, children }: { label: ReactNode; children: ReactNode }) {
  return <div className="flex min-h-11 items-center justify-between gap-4 border-b border-border py-1.5 last:border-b-0"><span className="text-faint">{label}</span><div className="flex min-w-0 items-center justify-end">{children}</div></div>;
}

function SegmentedControl({ children, ariaLabel }: { children: ReactNode; ariaLabel: string }) {
  return <div className="inline-flex overflow-hidden rounded-md border border-input divide-x divide-border" role="group" aria-label={ariaLabel}>{children}</div>;
}

function SegmentButton({ selected, children, ...props }: ButtonHTMLAttributes<HTMLButtonElement> & { selected: boolean }) {
  return <button type="button" aria-pressed={selected} className={cn("px-2.5 py-1 transition-colors", selected ? "bg-foreground/15 text-foreground" : "text-muted-foreground hover:bg-accent hover:text-foreground")} {...props}>{children}</button>;
}

function missingCatalogRow(modelId: string): CanonicalModelRow {
  return {
    id: modelId,
    displayName: modelId.split("/").at(-1) ?? modelId,
    deprecated: false,
    offerings: [],
  };
}
