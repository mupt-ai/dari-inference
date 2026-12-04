import { useState } from "react";
import { Laptop, Pencil } from "lucide-react";

import { HelpTooltip } from "@/components/EvalFormSections";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { LinkDevice, LinkPlan } from "@/lib/linkPlans";
import { renameLinkDevice } from "@/lib/personalEndpoint";
import { cn } from "@/lib/utils";

// The user's computers, which hold their plans: whether each is online, how
// many plans it holds, and the user's name for it.
export function LinkComputers({
  devices,
  plans,
  onRenamed,
}: {
  devices: LinkDevice[];
  plans: LinkPlan[];
  onRenamed: (device: LinkDevice) => void;
}) {
  return (
    <div className="space-y-4">
      <h2 className="inline-flex items-center gap-1.5 text-base font-medium">
        Your Computers
        <HelpTooltip label="About your computers">
          The computers paired to your Dari account. Your plans stay on them,
          and each plan serves only while a computer holding it is online.
        </HelpTooltip>
      </h2>
      {devices.length === 0 ? (
        <div className="border border-border bg-card px-3 py-3 text-sm text-muted-foreground">
          No Computers Paired
        </div>
      ) : (
        <ul className="divide-y divide-border border border-border bg-card">
          {devices.map((device) => (
            <ComputerRow
              key={device.id}
              device={device}
              held={plans.filter((plan) => plan.device?.id === device.id).length}
              onRenamed={onRenamed}
            />
          ))}
        </ul>
      )}
    </div>
  );
}

function ComputerRow({
  device,
  held,
  onRenamed,
}: {
  device: LinkDevice;
  held: number;
  onRenamed: (device: LinkDevice) => void;
}) {
  // The name being typed; null while not renaming.
  const [name, setName] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save() {
    if (name === null) return;
    setSaving(true);
    setError(null);
    try {
      onRenamed(await renameLinkDevice(device.id, name.trim()));
      setName(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  }

  return (
    <li className="px-3 py-2 text-sm">
      <div className="flex min-h-7 items-center gap-3">
        <Laptop className="size-4 text-muted-foreground" aria-hidden="true" />
        {name === null ? (
          <>
            <span className="min-w-0 truncate">{device.name}</span>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              className="size-6 text-muted-foreground"
              aria-label={`Rename ${device.name}`}
              onClick={() => setName(device.name)}
            >
              <Pencil className="size-3" aria-hidden="true" />
            </Button>
            <span className="flex-1" />
          </>
        ) : (
          <form
            className="flex flex-1 items-center gap-2"
            onSubmit={(event) => {
              event.preventDefault();
              void save();
            }}
          >
            <Input
              autoFocus
              value={name}
              maxLength={64}
              disabled={saving}
              aria-label={`Name For ${device.name}`}
              onChange={(event) => setName(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Escape") setName(null);
              }}
              className="h-7 w-64 text-sm"
            />
            <Button type="submit" size="sm" disabled={saving} className="h-7">
              Save
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={saving}
              className="h-7"
              onClick={() => setName(null)}
            >
              Cancel
            </Button>
          </form>
        )}
        <span className="text-xs text-muted-foreground tabular-nums">
          {held} {held === 1 ? "Plan" : "Plans"}
        </span>
        <span
          className={cn(
            "inline-flex w-16 items-center gap-1.5 text-xs",
            device.online ? "text-foreground" : "text-muted-foreground",
          )}
        >
          <span
            aria-hidden="true"
            className={cn(
              "size-1.5 rounded-full",
              device.online ? "bg-brand" : "bg-muted-foreground/50",
            )}
          />
          {device.online ? "Online" : "Offline"}
        </span>
      </div>
      {error ? (
        <p role="alert" className="mt-1 text-xs text-destructive">
          {error}
        </p>
      ) : null}
    </li>
  );
}
