import { RouterEvalChecklist } from "@/components/RouterEvalChecklist";
import { RouterModelChecklist } from "@/components/RouterModelChecklist";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import type {
  EvalSummary,
  ProviderKeySource,
  RouterModelGroup,
} from "@/lib/auth";
import { providerLabel } from "@/routes/routerModels";

const SOURCE_OPTIONS: { value: ProviderKeySource; label: string }[] = [
  { value: "managed", label: "Managed" },
  { value: "user", label: "Use My Key" },
];

export function RouterModelsKeysSection({
  modelGroups,
  modelCatalogError,
  models,
  onModelsChange,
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
  models: string[];
  onModelsChange: (next: string[]) => void;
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
  return (
    <div>
      {modelCatalogError ? (
        <div className="border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {modelCatalogError}
        </div>
      ) : modelGroups === null ? (
        <p className="text-sm text-muted-foreground" aria-live="polite">
          Loading models…
        </p>
      ) : (
        <RouterModelChecklist
          groups={modelGroups}
          value={models}
          onChange={onModelsChange}
          disabled={disabled}
        />
      )}

      <Separator className="my-6" />

      <RouterProviderKeysFields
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
          {missingUserKeyProviders.map(providerLabel).join(", ")} to{" "}
          {missingKeysAction}.
        </p>
      ) : null}
    </div>
  );
}

export function RouterRoutingSection({
  evals,
  evalsError,
  evalIds,
  onEvalIdsChange,
  disabled,
}: {
  evals: EvalSummary[] | null;
  evalsError: string | null;
  evalIds: string[];
  onEvalIdsChange: (next: string[]) => void;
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
        Loading evals…
      </p>
    );
  }
  return (
    <RouterEvalChecklist
      evals={evals}
      value={evalIds}
      onChange={onEvalIdsChange}
      disabled={disabled}
    />
  );
}

function RouterProviderKeysFields({
  providers,
  providerKeys,
  providerKeySources,
  onProviderKeyChange,
  onProviderKeySourceChange,
  disabled,
  configuredUserKeyProviders = [],
  formId,
}: {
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

  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-[max-content_max-content_minmax(0,1fr)] sm:items-center">
      {providers.map((provider) => {
        const hasStoredKey = configuredUserKeyProviders.includes(provider);
        const label = providerLabel(provider);
        const source = providerKeySources[provider] ?? "managed";
        return (
          <div key={provider} className="flex flex-col gap-2 sm:contents">
            <span className="shrink-0 text-sm text-foreground">{label}</span>
            <div
              className="inline-flex h-8 shrink-0 overflow-hidden rounded-md border border-border bg-muted/30 text-xs"
              role="group"
              aria-label={`${label} key source`}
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
                  disabled={disabled}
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
                      ? "Leave blank to keep current key"
                      : `${label} API key`
                  }
                  aria-label={`${label} API key`}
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
