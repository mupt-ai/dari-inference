import { useEffect, useState } from "react";

import { HelpTooltip } from "@/components/EvalFormSections";
import { Button } from "@/components/ui/button";
import {
  getDreamer,
  startDreamer,
  stopDreamer,
  type DreamerStatus,
} from "@/lib/dreamer";
import { errorMessage, formatDateTime } from "@/lib/utils";

export function DreamerPanel({ organizationId }: { organizationId: string }) {
  const [status, setStatus] = useState<DreamerStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setStatus(null);
    setError(null);
    getDreamer(organizationId)
      .then((next) => {
        if (!cancelled) setStatus(next);
      })
      .catch((caught: unknown) => {
        if (!cancelled) setError(errorMessage(caught));
      });
    return () => {
      cancelled = true;
    };
  }, [organizationId]);

  async function toggle() {
    if (status === null) return;
    setBusy(true);
    setError(null);
    try {
      setStatus(await (status.running ? stopDreamer : startDreamer)(organizationId));
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  // Deployments without the dreamer hide it.
  if (status?.available === false) return null;

  return (
    <section className="space-y-3">
      <div className="inline-flex items-center gap-1.5">
        <h2 className="text-sm font-medium">Dreamer</h2>
        <HelpTooltip label="About Dreamer">
          A cloud sandbox of your own. Its only credential routes model calls through your
          routers and subscriptions and reads your own conversations. It stops after{" "}
          {status?.idle_stop_minutes ?? 30} idle minutes; only files in{" "}
          {status?.home ?? "its home directory"} carry over to the next start.
        </HelpTooltip>
      </div>
      {error ? (
        <div role="alert" className="rounded-md border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {error}
        </div>
      ) : null}
      <div className="flex min-h-11 items-center justify-between gap-4 border border-border bg-card px-4 py-1.5">
        <div className="flex min-w-0 items-center gap-2 text-sm">
          {status === null ? (
            <span className="text-muted-foreground">{error ? "Unavailable" : "Loading…"}</span>
          ) : status.running ? (
            <>
              <span className="h-1.5 w-1.5 rounded-full bg-brand" aria-hidden />
              <span>Running</span>
              {status.started_at ? (
                <span className="text-xs text-faint">since {formatDateTime(status.started_at)}</span>
              ) : null}
            </>
          ) : (
            <span className="text-muted-foreground">Stopped</span>
          )}
        </div>
        <Button
          type="button"
          size="sm"
          variant={status?.running ? "outline" : "default"}
          disabled={status === null || busy}
          onClick={toggle}
        >
          {busy ? (status?.running ? "Stopping…" : "Starting…") : status?.running ? "Stop" : "Start"}
        </Button>
      </div>
    </section>
  );
}
