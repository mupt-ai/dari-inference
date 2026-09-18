import { useMemo, useState, type ButtonHTMLAttributes, type ReactNode } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { Plus, Search, Trash2, X } from "lucide-react";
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
import type { OrganizationCredential, RouterModelGroup } from "@/lib/auth";
import type { ProviderKeyMode } from "@/lib/routerProviderCredentials";
import {
  addCanonicalModels,
  canonicalModelRows,
  deselectCanonicalModel,
  selectedOffering,
  selectableCanonicalModelRows,
  selectModelProvider,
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

        {notice ? <div role="status" className="border border-brand/40 bg-brand/10 px-3 py-2 text-xs text-brand">{notice}</div> : null}

        {selectedRows.length ? (
          <div className="flex flex-col gap-3">
            {selectedRows.map((row) => {
              const requestedProvider = modelProviders?.[row.id];
              const offering = selectedOffering(row, requestedProvider);
              const unavailable = row.offerings.length === 0 || (requestedProvider !== undefined && !offering);
              const displayOffering = offering ?? row.offerings[0];
              const model = displayOffering?.model;
              const fastEnabled = (fastModels ?? []).includes(row.id);
              const displayedCost = fastEnabled && model?.fast_mode_cost ? model.fast_mode_cost : model?.cost;
              const supportedLevels = THINKING_LEVEL_OPTIONS.filter((level) =>
                model?.supported_thinking_levels == null || model.supported_thinking_levels.includes(level.value),
              );
              const credentialEditing =
                !readonly &&
                providerCredentialIds !== undefined &&
                providerKeyModes !== undefined &&
                onProviderCredentialChange !== undefined &&
                onProviderKeyModeChange !== undefined;
              return (
                <div key={row.id} className="border border-border bg-card px-3 pb-1 pt-3 sm:px-4 sm:pt-4">
                  <div className="flex items-start justify-between gap-4">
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
                      {readonly ? null : (
                        <Tooltip>
                          <TooltipTrigger asChild>
                            <button
                              type="button"
                              aria-label={`Remove ${row.displayName}`}
                              className="inline-flex h-7 w-7 items-center justify-center border border-transparent text-muted-foreground transition-colors hover:border-destructive/50 hover:bg-destructive/10 hover:text-destructive focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-50"
                              onClick={() => applyState(deselectCanonicalModel(state, row.id))}
                              disabled={disabled}
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </TooltipTrigger>
                          <TooltipContent className="rounded-none shadow-none">Remove Model</TooltipContent>
                        </Tooltip>
                      )}
                    </div>
                  </div>

                  {unavailable ? (
                    <div className="mt-3 border border-destructive/50 bg-destructive/10 p-2 text-xs text-destructive-foreground">
                      {row.offerings.length
                        ? <>Saved provider “{requestedProvider}” is unavailable. Choose an available provider below to repair this model.</>
                        : <>This saved model is no longer available in the catalog. {readonly ? "Its saved configuration is shown for reference." : "Remove it or add a currently available model."}</>}
                    </div>
                  ) : null}

                  <div className="mt-3 border-t border-border text-xs">
                    {credentialEditing && displayOffering ? (
                      <ModelCredentialSourceRows
                        row={row}
                        currentProvider={displayOffering.model.provider}
                        providerUnavailable={unavailable}
                        groups={groups}
                        credentials={credentials ?? null}
                        credentialsError={credentialsError ?? null}
                        providerCredentialIds={providerCredentialIds}
                        providerKeyModes={providerKeyModes}
                        onProviderChange={(provider) => switchProvider(row, provider)}
                        onProviderCredentialChange={onProviderCredentialChange}
                        onProviderKeyModeChange={onProviderKeyModeChange}
                        disabled={disabled}
                      />
                    ) : null}

                    {!credentialEditing ? (
                      <ControlGroup label="Execution Provider">
                        {readonly || (!unavailable && row.offerings.length === 1) ? (
                          <span className="text-foreground">{unavailable ? `Unavailable: ${requestedProvider ?? "Model"}` : displayOffering?.providerLabel}</span>
                        ) : row.offerings.length ? (
                          <SegmentedControl ariaLabel={`Provider for ${row.displayName}`}>
                            {row.offerings.map((item) => (
                              <SegmentButton key={item.model.provider} selected={offering?.model.provider === item.model.provider} onClick={() => switchProvider(row, item.model.provider)} disabled={disabled}>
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
                      {catalogReadOnly ? (
                        <span className="text-foreground">{supportedLevels.map((level) => level.label).join(", ") || "Unsupported"}</span>
                      ) : readonly || !model ? (
                        <span className="text-foreground">{(value?.[row.id] ?? []).map(thinkingLevelLabel).join(", ") || "None"}</span>
                      ) : (
                        <SegmentedControl ariaLabel={`Thinking Levels for ${row.displayName}`}>
                          {supportedLevels.map((level) => {
                            const active = value?.[row.id]?.includes(level.value) ?? false;
                            return (
                              <SegmentButton key={level.value} selected={active} disabled={disabled} onClick={() => {
                                const current = new Set(value?.[row.id] ?? []);
                                if (active) current.delete(level.value); else current.add(level.value);
                                if (!current.size) return;
                                onChange?.({ ...(value ?? {}), [row.id]: THINKING_LEVEL_OPTIONS.map((item) => item.value).filter((item) => current.has(item)) });
                              }}>{level.label}</SegmentButton>
                            );
                          })}
                        </SegmentedControl>
                      )}
                    </ControlGroup>

                    {model?.supports_fast_mode ? (
                      <ControlGroup label="Fast Mode">
                        {readonly ? <span className="text-foreground">{catalogReadOnly ? "Supported" : fastEnabled ? "Enabled" : "Disabled"}</span> : (
                          <label className="flex items-center gap-2 text-foreground">
                            <Checkbox checked={fastEnabled} onChange={() => onFastModelsChange?.(fastEnabled ? (fastModels ?? []).filter((id) => id !== row.id) : [...(fastModels ?? []), row.id])} disabled={disabled} aria-label={`${fastEnabled ? "Disable" : "Enable"} Fast Mode for ${row.displayName}`} />
                            Enabled
                          </label>
                        )}
                      </ControlGroup>
                    ) : null}
                  </div>
                </div>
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
      <ControlGroup label="Credential Source">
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
        <ControlGroup label="Saved Credential">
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

function modelFamilyLabel(modelId: string) {
  const family = modelId.split("/", 1)[0];
  return ({ openai: "OpenAI", anthropic: "Anthropic", xai: "xAI", meta: "Meta", fireworks: "Fireworks" } as Record<string, string>)[family] ?? family;
}
