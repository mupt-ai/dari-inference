import { useEffect, useState } from "react";
import { Trash2 } from "lucide-react";

import { HelpTooltip } from "@/components/EvalFormSections";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { listLinkPlans, removeLinkPlan } from "@/lib/personalEndpoint";
import { planName, type LinkPlan } from "@/lib/linkPlans";

const errorMessage = (e: unknown) => (e instanceof Error ? e.message : String(e));

// The API keys added through Dari Link. They belong to the user, not to an
// organization, so every organization lists the same ones.
export function PersonalApiKeys({ disabled = false }: { disabled?: boolean }) {
  const [keys, setKeys] = useState<LinkPlan[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState<LinkPlan | null>(null);
  const [removing, setRemoving] = useState(false);
  const [removeError, setRemoveError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    listLinkPlans()
      .then((plans) => {
        if (!cancelled) setKeys(plans.filter((plan) => plan.kind === "api_key"));
      })
      .catch((e) => {
        if (!cancelled) setError(errorMessage(e));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  async function remove() {
    if (!pending) return;
    const target = pending;
    setRemoving(true);
    setRemoveError(null);
    try {
      await removeLinkPlan(target.id);
      setKeys((current) => current?.filter((key) => key.id !== target.id) ?? current);
      setPending(null);
    } catch (e) {
      setRemoveError(errorMessage(e));
    } finally {
      setRemoving(false);
    }
  }

  return (
    <div className="space-y-4">
      <h2 className="inline-flex items-center gap-1.5 text-base font-medium">
        Personal API Keys
        <HelpTooltip label="About personal API keys">
          Keys you added through Dari Link. They belong to you, not to an
          organization, so every organization lists them. Only your own
          endpoints and the apps you connected can use them.
        </HelpTooltip>
      </h2>

      {error ? (
        <div className="rounded-md border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {error}
        </div>
      ) : keys === null ? (
        <div className="text-sm text-muted-foreground">Loading…</div>
      ) : keys.length === 0 ? (
        <div className="border border-border bg-card px-3 py-3 text-sm text-muted-foreground">
          No Personal API Keys
        </div>
      ) : (
        <ul className="divide-y divide-border border border-border bg-card">
          {keys.map((key) => (
            <li
              key={key.id}
              className="flex items-center justify-between gap-3 px-3 py-2"
            >
              <div className="min-w-0">
                <div className="truncate text-sm text-foreground">
                  {key.title}
                </div>
                <div className="truncate text-xs text-muted-foreground">
                  {planName(key)}
                </div>
              </div>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                disabled={disabled || removing}
                onClick={() => setPending(key)}
                aria-label={`Remove ${key.title} ${planName(key)}`}
                className="h-6 px-2 text-xs"
              >
                <Trash2 className="mr-1 size-3" aria-hidden="true" />
                Remove
              </Button>
            </li>
          ))}
        </ul>
      )}

      <ConfirmDialog
        open={pending !== null}
        onOpenChange={(open) => {
          if (!open && !removing) {
            setPending(null);
            setRemoveError(null);
          }
        }}
        title={`Remove ${pending ? `${pending.title} ${planName(pending)}` : "Key"}?`}
        description="Your endpoints and connected apps stop using this key. An endpoint or app left with no plans or keys ends."
        confirmLabel="Remove"
        cancelLabel="Cancel"
        variant="destructive"
        confirming={removing}
        onConfirm={remove}
        error={removeError}
      />
    </div>
  );
}
