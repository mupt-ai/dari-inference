import { Input } from "@/components/ui/input";
import type { ProviderKeySource } from "@/lib/auth";
import { providerLabel } from "@/routes/routerModels";

const SOURCE_OPTIONS: { value: ProviderKeySource; label: string }[] = [
  { value: "managed", label: "Managed" },
  { value: "user", label: "Use my key" },
];

export function RouterSectionHeader({
  title,
  description,
}: {
  title: string;
  description: string;
}) {
  return (
    <div className="mb-4 min-h-8">
      <h2 className="text-base font-medium">{title}</h2>
      <p className="mt-1 text-xs text-muted-foreground">{description}</p>
    </div>
  );
}

export function RouterProviderKeysFields({
  providers,
  providerKeys,
  providerKeySources,
  onProviderKeyChange,
  onProviderKeySourceChange,
  disabled,
  configuredProviders = [],
  configuredProviderSources = {},
  emptyMessage = "Select at least one model to configure provider keys.",
  formId,
}: {
  providers: string[];
  providerKeys: Record<string, string>;
  providerKeySources: Record<string, ProviderKeySource>;
  onProviderKeyChange: (provider: string, value: string) => void;
  onProviderKeySourceChange: (provider: string, source: ProviderKeySource) => void;
  disabled?: boolean;
  configuredProviders?: string[];
  configuredProviderSources?: Record<string, ProviderKeySource>;
  emptyMessage?: string;
  formId: string;
}) {
  if (providers.length === 0) {
    return <p className="text-sm text-muted-foreground">{emptyMessage}</p>;
  }

  return (
    <div className="space-y-3">
      {providers.map((provider) => {
        const configured = configuredProviders.includes(provider);
        const label = providerLabel(provider);
        const source =
          providerKeySources[provider] ??
          configuredProviderSources[provider] ??
          "managed";
        return (
          <div
            key={provider}
            className="flex flex-col gap-2 sm:flex-row sm:items-center sm:gap-3"
          >
            <span className="text-sm text-foreground sm:w-32 sm:shrink-0">
              {label}
            </span>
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
            <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2 sm:gap-3">
              {source === "user" ? (
                <>
                  <Input
                    id={`provider-key-${provider}`}
                    form={formId}
                    type="password"
                    value={providerKeys[provider] ?? ""}
                    onChange={(event) =>
                      onProviderKeyChange(provider, event.target.value)
                    }
                    placeholder={
                      configured && configuredProviderSources[provider] === "user"
                        ? "Leave blank to keep current key"
                        : `${label} API key`
                    }
                    aria-label={`${label} API key`}
                    disabled={disabled}
                    className="h-8 min-w-0 flex-1 basis-48 px-2 font-mono text-sm"
                  />
                  <span className="shrink-0 rounded-full border border-border px-2 py-0.5 text-xs text-muted-foreground">
                    {configured && configuredProviderSources[provider] === "user"
                      ? "Configured"
                      : "Required"}
                  </span>
                </>
              ) : (
                <p className="text-xs text-muted-foreground">
                  Dari will use its managed {label} key for router traffic.
                </p>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}
