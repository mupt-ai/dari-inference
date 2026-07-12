import { X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import type { AdminRouterModelInput } from "@/lib/admin";
import type { RouterModelGroup } from "@/lib/auth";

export type EditableRouterModel = {
  rowId: string;
  id: string;
  provider: AdminRouterModelInput["provider"];
  displayName: string;
  inputCost: string;
  outputCost: string;
  cachedInputCost: string;
  cacheWriteCost: string;
  // Catalog values the row was loaded with. A blank cost cell only sends an
  // explicit clear when it had a stored rate; otherwise the field is omitted
  // so the backend preserves whatever is already persisted.
  storedCachedInputCost: number | null;
  storedCacheWriteCost: number | null;
};

export function RouterModelCatalogEditor({
  rows,
  saving,
  onChange,
  onSave,
}: {
  rows: EditableRouterModel[] | null;
  saving: boolean;
  onChange: (next: EditableRouterModel[]) => void;
  onSave: () => void;
}) {
  if (rows === null) {
    return (
      <div className="space-y-2">
        <Skeleton className="h-10 w-full" />
        <Skeleton className="h-10 w-full" />
        <Skeleton className="h-10 w-3/4" />
      </div>
    );
  }

  const updateRow = (rowId: string, patch: Partial<EditableRouterModel>) => {
    onChange(rows.map((row) => (row.rowId === rowId ? { ...row, ...patch } : row)));
  };
  const removeRow = (rowId: string) => {
    onChange(rows.filter((row) => row.rowId !== rowId));
  };
  const addRow = () => {
    onChange([...rows, newRouterModelRow()]);
  };

  return (
    <div className="space-y-4">
      <div className="overflow-x-auto border border-border">
        <table className="w-full min-w-[1100px] text-left text-sm">
          <thead className="whitespace-nowrap border-b border-border text-xs uppercase tracking-widest text-muted-foreground">
            <tr>
              <th className="px-3 py-2 font-medium">Provider</th>
              <th className="px-3 py-2 font-medium">Model ID</th>
              <th className="px-3 py-2 font-medium">Display Name</th>
              <th className="px-3 py-2 font-medium">Input $/MTok</th>
              <th className="px-3 py-2 font-medium">Output $/MTok</th>
              <th className="px-3 py-2 font-medium">Cached Input $/MTok</th>
              <th className="px-3 py-2 font-medium">Cache Write $/MTok</th>
              <th className="w-12 px-3 py-2 font-medium" aria-label="Actions" />
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {rows.map((row) => (
              <tr key={row.rowId}>
                <td className="px-3 py-2 align-middle">
                  <Input
                    value={row.provider}
                    onChange={(e) =>
                      updateRow(row.rowId, { provider: e.target.value })
                    }
                    placeholder="openai"
                    disabled={saving}
                    aria-label="Provider"
                    className="min-w-[8rem]"
                  />
                </td>
                <td className="px-3 py-2 align-middle">
                  <Input
                    value={row.id}
                    onChange={(e) => updateRow(row.rowId, { id: e.target.value })}
                    placeholder="openai/model-id"
                    disabled={saving}
                    aria-label="Model ID"
                    className="min-w-[22rem] font-mono"
                  />
                </td>
                <td className="px-3 py-2 align-middle">
                  <Input
                    value={row.displayName}
                    onChange={(e) =>
                      updateRow(row.rowId, { displayName: e.target.value })
                    }
                    placeholder="Model Name"
                    disabled={saving}
                    aria-label="Display Name"
                    className="min-w-[12rem]"
                  />
                </td>
                <td className="px-3 py-2 align-middle">
                  <Input
                    value={row.inputCost}
                    onChange={(e) =>
                      updateRow(row.rowId, { inputCost: e.target.value })
                    }
                    placeholder="0"
                    inputMode="decimal"
                    disabled={saving}
                    aria-label="Input Cost Per MTok"
                    className="min-w-[7rem]"
                  />
                </td>
                <td className="px-3 py-2 align-middle">
                  <Input
                    value={row.outputCost}
                    onChange={(e) =>
                      updateRow(row.rowId, { outputCost: e.target.value })
                    }
                    placeholder="0"
                    inputMode="decimal"
                    disabled={saving}
                    aria-label="Output Cost Per MTok"
                    className="min-w-[7rem]"
                  />
                </td>
                <td className="px-3 py-2 align-middle">
                  <Input
                    value={row.cachedInputCost}
                    onChange={(e) =>
                      updateRow(row.rowId, { cachedInputCost: e.target.value })
                    }
                    placeholder="Input Rate"
                    inputMode="decimal"
                    disabled={saving}
                    aria-label="Cached Input Cost Per MTok"
                    className="min-w-[7rem]"
                  />
                </td>
                <td className="px-3 py-2 align-middle">
                  <Input
                    value={row.cacheWriteCost}
                    onChange={(e) =>
                      updateRow(row.rowId, { cacheWriteCost: e.target.value })
                    }
                    placeholder="Input Rate"
                    inputMode="decimal"
                    disabled={saving}
                    aria-label="Cache Write Cost Per MTok"
                    className="min-w-[7rem]"
                  />
                </td>
                <td className="px-3 py-2 text-right align-middle">
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    onClick={() => removeRow(row.rowId)}
                    disabled={saving}
                    aria-label={`Remove ${row.id || "Model"}`}
                  >
                    <X className="h-4 w-4" />
                  </Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <p className="text-xs text-muted-foreground">
          Provider controls catalog grouping. Model IDs still need a routable
          prefix such as openai/, anthropic/, or fireworks/.
        </p>
        <div className="flex shrink-0 gap-2">
          <Button type="button" variant="outline" onClick={addRow} disabled={saving}>
            Add Model
          </Button>
          <Button
            type="button"
            onClick={onSave}
            disabled={saving || rows.length === 0}
          >
            {saving ? "Saving…" : "Save Models"}
          </Button>
        </div>
      </div>
    </div>
  );
}

function newRouterModelRow(): EditableRouterModel {
  return {
    rowId: `new-${Date.now()}-${Math.random().toString(16).slice(2)}`,
    id: "",
    provider: "",
    displayName: "",
    inputCost: "",
    outputCost: "",
    cachedInputCost: "",
    cacheWriteCost: "",
    storedCachedInputCost: null,
    storedCacheWriteCost: null,
  };
}

export function flattenRouterModelGroups(
  groups: RouterModelGroup[],
): EditableRouterModel[] {
  let index = 0;
  return groups.flatMap((group) =>
    group.models.map((model) => ({
      rowId: `${model.id}-${index++}`,
      id: model.id,
      provider: model.provider,
      displayName: model.display_name,
      inputCost: String(model.cost.input),
      outputCost: String(model.cost.output),
      cachedInputCost:
        model.cost.cached_input == null ? "" : String(model.cost.cached_input),
      cacheWriteCost:
        model.cost.cache_write == null ? "" : String(model.cost.cache_write),
      storedCachedInputCost: model.cost.cached_input ?? null,
      storedCacheWriteCost: model.cost.cache_write ?? null,
    })),
  );
}

export function parseRouterModelRows(
  rows: EditableRouterModel[],
): AdminRouterModelInput[] | string {
  if (rows.length === 0) return "At least one router model is required.";
  const seen = new Set<string>();
  const parsed: AdminRouterModelInput[] = [];
  for (const [index, row] of rows.entries()) {
    const label = `Row ${index + 1}`;
    const id = row.id.trim();
    const displayName = row.displayName.trim();
    const provider = row.provider.trim();
    if (!id) return `${label}: Model ID is required.`;
    if (!provider) return `${label}: Provider is required.`;
    if (!displayName) return `${label}: Display Name is required.`;
    if (seen.has(id)) return `${label}: Duplicate Model ID.`;
    if (!row.inputCost.trim()) return `${label}: Input cost is required.`;
    if (!row.outputCost.trim()) return `${label}: Output cost is required.`;
    const input = Number(row.inputCost);
    const output = Number(row.outputCost);
    const cachedInput = parseOptionalCost(row.cachedInputCost);
    const cacheWrite = parseOptionalCost(row.cacheWriteCost);
    if (!Number.isFinite(input) || input < 0) {
      return `${label}: Input cost must be a non-negative number.`;
    }
    if (!Number.isFinite(output) || output < 0) {
      return `${label}: Output cost must be a non-negative number.`;
    }
    if (!cachedInput.ok) {
      return `${label}: Cached Input cost must be a non-negative number.`;
    }
    if (!cacheWrite.ok) {
      return `${label}: Cache Write cost must be a non-negative number.`;
    }
    seen.add(id);
    parsed.push({
      id,
      provider,
      display_name: displayName,
      cost: {
        input,
        output,
        cached_input: optionalCostField(cachedInput.value, row.storedCachedInputCost),
        cache_write: optionalCostField(cacheWrite.value, row.storedCacheWriteCost),
      },
    });
  }
  return parsed;
}

// Blank cells clear a rate only when one was stored; otherwise omit the field
// entirely (undefined is dropped from the JSON body) so saves that never
// touched a cached column cannot wipe rates persisted by other clients.
function optionalCostField(
  parsed: number | null,
  stored: number | null,
): number | null | undefined {
  if (parsed !== null) return parsed;
  return stored === null ? undefined : null;
}

type OptionalCostParseResult =
  | { ok: true; value: number | null }
  | { ok: false };

function parseOptionalCost(value: string): OptionalCostParseResult {
  const trimmed = value.trim();
  if (!trimmed) return { ok: true, value: null };
  const parsed = Number(trimmed);
  if (!Number.isFinite(parsed) || parsed < 0) return { ok: false };
  return { ok: true, value: parsed };
}
