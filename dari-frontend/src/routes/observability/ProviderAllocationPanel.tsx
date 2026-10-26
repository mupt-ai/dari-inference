import { useMemo, useState } from "react";

import type { RoutingActivityModel } from "@/lib/routingActivity";
import { routeLabel } from "@/lib/reasoning";
import { ProviderAllocationChart } from "@/routes/observability/ProviderAllocationChart";
import {
  HorizontalBars,
  Panel,
  SectionHeader,
} from "@/routes/observability/activityComponents";
import {
  OTHER_MODELS_COLOR,
  modelRouteKey,
} from "@/routes/observability/modelColors";

export function ProviderAllocationPanel({
  models,
  colors,
}: {
  models: RoutingActivityModel[];
  colors: Map<string, string>;
}) {
  const [hiddenModelIds, setHiddenModelIds] = useState<string[]>([]);
  const modelRows = useMemo(
    () => buildModelRows(models, colors),
    [colors, models],
  );

  const toggleModel = (modelId: string) => {
    setHiddenModelIds((current) =>
      current.includes(modelId)
        ? current.filter((item) => item !== modelId)
        : [...current, modelId],
    );
  };

  return (
    <Panel>
      <div className="grid xl:grid-cols-[minmax(0,1.7fr)_minmax(18rem,0.8fr)]">
        <div className="min-w-0 p-4 xl:border-r xl:border-border">
          <ProviderAllocationChart
            models={models}
            colors={colors}
            hiddenModelIds={hiddenModelIds}
          />
        </div>
        <div className="min-w-0 border-t border-border p-4 xl:border-t-0">
          <SectionHeader title="Model Mix" />
          <div className="mt-5 max-h-[18.75rem] overflow-y-auto overscroll-contain pr-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
            <HorizontalBars
              rows={modelRows}
              selectedValues={modelRows
                .filter((model) => !hiddenModelIds.includes(model.id))
                .map((model) => model.id)}
              onToggle={toggleModel}
            />
          </div>
        </div>
      </div>
    </Panel>
  );
}

function buildModelRows(
  models: RoutingActivityModel[],
  colors: Map<string, string>,
) {
  const rows = new Map<
    string,
    { id: string; label: string; value: number; color: string }
  >();

  for (const model of models) {
    if (!model.provider) continue;
    const id = modelRouteKey(model.model, model.thinking_level, model.provider);
    const current = rows.get(id);
    rows.set(id, {
      id,
      label: routeLabel(model.model, model.thinking_level),
      value: (current?.value ?? 0) + model.model_steps,
      color: colors.get(id) ?? OTHER_MODELS_COLOR,
    });
  }

  return Array.from(rows.values()).sort(
    (left, right) =>
      right.value - left.value || left.label.localeCompare(right.label),
  );
}
