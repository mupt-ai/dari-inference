import { Input } from "@/components/ui/input";
import { providerLabel } from "@/routes/routerModels";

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
  onProviderKeysChange,
  disabled,
  configuredProviders = [],
  emptyMessage = "Select at least one model to configure provider keys.",
  formId,
}: {
  providers: string[];
  providerKeys: Record<string, string>;
  onProviderKeysChange: (next: Record<string, string>) => void;
  disabled?: boolean;
  configuredProviders?: string[];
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
        return (
          <div
            key={provider}
            className="grid gap-2 sm:grid-cols-[140px_minmax(0,1fr)_96px] sm:items-center sm:gap-3"
          >
            <label
              htmlFor={`provider-key-${provider}`}
              className="text-sm text-foreground"
            >
              {label}
            </label>
            <Input
              id={`provider-key-${provider}`}
              form={formId}
              type="password"
              value={providerKeys[provider] ?? ""}
              onChange={(event) =>
                onProviderKeysChange({
                  ...providerKeys,
                  [provider]: event.target.value,
                })
              }
              placeholder={
                configured ? "Leave blank to keep current key" : `${label} API key`
              }
              disabled={disabled}
              className="h-8 px-2 font-mono text-sm"
            />
            <span className="w-fit rounded-full border border-border px-2 py-0.5 text-xs text-muted-foreground sm:justify-self-end">
              {configured ? "Configured" : "Required"}
            </span>
          </div>
        );
      })}
    </div>
  );
}
