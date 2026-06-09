import { useMemo, useState } from "react";
import { Search } from "lucide-react";

import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import type { RouterModel, RouterModelGroup } from "@/lib/auth";
import { modelCostLabel, modelDisplayName } from "@/routes/routerModels";

export function RouterModelChecklist({
  groups: catalogGroups,
  value,
  onChange,
  disabled,
}: {
  groups: RouterModelGroup[];
  value: string[];
  onChange: (next: string[]) => void;
  disabled?: boolean;
}) {
  const [query, setQuery] = useState("");
  const selected = useMemo(() => new Set(value), [value]);

  const groups = useMemo(() => {
    const q = query.trim().toLowerCase();
    const catalogIds = new Set(
      catalogGroups.flatMap((group) => group.models.map((model) => model.id))
    );
    const unavailableModels = value
      .filter((modelId) => !catalogIds.has(modelId))
      .map((modelId) => ({
        id: modelId,
        provider: "unavailable",
        display_name: modelId,
        cost: { input: 0, output: 0 },
      }));
    return [
      ...catalogGroups,
      ...(unavailableModels.length > 0
        ? [
            {
              provider: "unavailable",
              provider_label: "Unavailable models",
              models: unavailableModels,
            },
          ]
        : []),
    ].map((group) => {
      const provider = group.provider_label.toLowerCase();
      return {
        provider: group.provider,
        provider_label: group.provider_label,
        models: q
          ? group.models.filter(
              (model) =>
                model.id.toLowerCase().includes(q) ||
                modelDisplayName(model).toLowerCase().includes(q) ||
                provider.includes(q) ||
                modelCostLabel(model).toLowerCase().includes(q)
            )
          : [...group.models],
      };
    }).filter((group) => group.models.length > 0);
  }, [catalogGroups, query, value]);

  const toggle = (model: string) => {
    const next = new Set(selected);
    if (next.has(model)) {
      next.delete(model);
    } else {
      next.add(model);
    }
    onChange([...next]);
  };

  const setGroup = (models: readonly RouterModel[], enabled: boolean) => {
    const next = new Set(selected);
    for (const model of models) {
      if (enabled) {
        next.add(model.id);
      } else {
        next.delete(model.id);
      }
    }
    onChange([...next]);
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between sm:gap-3">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Filter models…"
            aria-label="Filter models"
            className="pl-9"
            disabled={disabled}
          />
        </div>
        <span className="shrink-0 text-xs text-muted-foreground">
          {value.length} selected
        </span>
      </div>

      <div className="max-h-[420px] space-y-4 overflow-y-auto pr-1">
        {groups.length === 0 ? (
          <div className="py-6 text-center text-sm text-muted-foreground">
            No models match “{query}”.
          </div>
        ) : (
          groups.map((group) => {
            const total = group.models.length;
            const count = group.models.filter((model) => selected.has(model.id)).length;
            const allEnabled = count === total;
            const filtered = query.trim().length > 0;
            const unavailable = group.provider === "unavailable";
            const actionLabel = filtered
              ? allEnabled
                ? "Clear shown"
                : "Select shown"
              : allEnabled
                ? "Clear"
                : "Select All";
            return (
              <div key={group.provider} className="space-y-2.5">
                <div className="flex items-center justify-between gap-2 border-b border-border pb-2">
                  <div className="flex items-center gap-2 text-sm font-medium">
                    {group.provider_label}
                    <span className="text-xs font-normal text-muted-foreground">
                      {count}/{total}
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={() => setGroup(group.models, unavailable ? false : !allEnabled)}
                    disabled={disabled}
                    className="text-xs text-muted-foreground hover:text-foreground disabled:opacity-50"
                  >
                    {unavailable ? "Clear" : actionLabel}
                  </button>
                </div>
                <div className="grid gap-x-6 gap-y-1.5 md:grid-cols-2">
                  {group.models.map((model) => (
                    <label
                      key={model.id}
                      title={unavailable ? model.id : `${model.id}\n${modelCostLabel(model)}`}
                      className="group/model flex h-7 min-w-0 cursor-pointer items-center gap-2 text-sm"
                    >
                      <Checkbox
                        checked={selected.has(model.id)}
                        onChange={() => toggle(model.id)}
                        disabled={disabled}
                      />
                      <code className="min-w-0 flex-1 truncate font-mono text-sm leading-none text-foreground">
                        {modelDisplayName(model)}
                      </code>
                      {!unavailable ? (
                        <span className="hidden shrink-0 text-xs text-muted-foreground opacity-0 transition-opacity group-hover/model:opacity-100 lg:inline">
                          {modelCostLabel(model)}
                        </span>
                      ) : null}
                    </label>
                  ))}
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
