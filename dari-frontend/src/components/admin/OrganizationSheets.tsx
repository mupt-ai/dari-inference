import { useEffect, useState, type FormEvent, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import {
  grantAdminCredits,
  updateAdminOrganizationLimits,
} from "@/lib/admin";

type GrantTarget = { id: string; name: string };
type LimitTarget = { id: string; name: string; concurrencyLimit: number };

export function LimitSheet({
  open,
  onOpenChange,
  target,
  onUpdated,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  target: LimitTarget;
  onUpdated: (orgName: string, limit: number) => void;
}) {
  const [limit, setLimit] = useState(String(target.concurrencyLimit));
  const [busy, setBusy] = useState(false);
  const [sheetError, setSheetError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setLimit(String(target.concurrencyLimit));
      setSheetError(null);
    }
  }, [open, target.concurrencyLimit]);

  async function handleSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const parsed = Number.parseInt(limit.trim(), 10);
    if (!Number.isFinite(parsed) || parsed < 1) {
      setSheetError("Concurrency limit must be a positive integer.");
      return;
    }
    setBusy(true);
    setSheetError(null);
    try {
      const updated = await updateAdminOrganizationLimits(target.id, {
        outstanding_message_limit: parsed,
      });
      onUpdated(target.name, updated.outstanding_message_limit);
    } catch (err) {
      setSheetError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="flex flex-col gap-6">
        <SheetHeader>
          <SheetTitle>Update Concurrency Limit</SheetTitle>
          <SheetDescription>
            Set how many queued or running messages {target.name} can have at once.
          </SheetDescription>
        </SheetHeader>

        <form
          onSubmit={handleSubmit}
          className="flex flex-1 flex-col gap-5 overflow-y-auto"
        >
          <Field label="Organization">
            <div className="text-sm">
              {target.name}
              <div className="font-mono text-xs text-muted-foreground">
                {target.id}
              </div>
            </div>
          </Field>

          <Field label="Concurrency Limit" htmlFor="concurrency-limit">
            <Input
              id="concurrency-limit"
              value={limit}
              onChange={(e) => setLimit(e.target.value)}
              inputMode="numeric"
              min={1}
              type="number"
              required
              autoFocus
            />
          </Field>

          {sheetError ? (
            <div className="border border-destructive/50 bg-destructive/10 p-3 text-sm">
              {sheetError}
            </div>
          ) : null}

          <SheetFooter className="mt-auto pt-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => onOpenChange(false)}
              disabled={busy}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={busy || !limit.trim()}>
              {busy ? "Saving…" : "Save Limit"}
            </Button>
          </SheetFooter>
        </form>
      </SheetContent>
    </Sheet>
  );
}

export function GrantSheet({
  open,
  onOpenChange,
  target,
  onGranted,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  target: GrantTarget;
  onGranted: (orgName: string, amount: string) => void;
}) {
  const [amountUsd, setAmountUsd] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [sheetError, setSheetError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setAmountUsd("");
      setNote("");
      setSheetError(null);
    }
  }, [open]);

  async function handleSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setBusy(true);
    setSheetError(null);
    try {
      const grant = await grantAdminCredits({
        organization_id: target.id,
        amount_usd: amountUsd.trim(),
        note: note.trim() || null,
      });
      onGranted(target.name, grant.amount_usd);
    } catch (err) {
      setSheetError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="flex flex-col gap-6">
        <SheetHeader>
          <SheetTitle>Grant Credits</SheetTitle>
          <SheetDescription>
            Add managed-runtime credits to {target.name}.
          </SheetDescription>
        </SheetHeader>

        <form
          onSubmit={handleSubmit}
          className="flex flex-1 flex-col gap-5 overflow-y-auto"
        >
          <Field label="Organization">
            <div className="text-sm">
              {target.name}
              <div className="font-mono text-xs text-muted-foreground">
                {target.id}
              </div>
            </div>
          </Field>

          <Field label="Amount (USD)" htmlFor="grant-amount">
            <Input
              id="grant-amount"
              value={amountUsd}
              onChange={(e) => setAmountUsd(e.target.value)}
              placeholder="0.00"
              inputMode="decimal"
              required
              autoFocus
            />
          </Field>

          <Field label="Note" htmlFor="grant-note" optional>
            <Input
              id="grant-note"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="e.g. Q2 partnership grant"
            />
          </Field>

          {sheetError ? (
            <div className="border border-destructive/50 bg-destructive/10 p-3 text-sm">
              {sheetError}
            </div>
          ) : null}

          <SheetFooter className="mt-auto pt-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => onOpenChange(false)}
              disabled={busy}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={busy || !amountUsd.trim()}>
              {busy ? "Granting…" : "Grant Credits"}
            </Button>
          </SheetFooter>
        </form>
      </SheetContent>
    </Sheet>
  );
}

function Field({
  label,
  htmlFor,
  optional,
  children,
}: {
  label: string;
  htmlFor?: string;
  optional?: boolean;
  children: ReactNode;
}) {
  return (
    <div className="flex flex-col gap-2">
      <label
        htmlFor={htmlFor}
        className="text-xs uppercase tracking-widest text-muted-foreground"
      >
        {label}
        {optional ? (
          <span className="ml-1 lowercase tracking-normal text-muted-foreground/70">
            (optional)
          </span>
        ) : null}
      </label>
      {children}
    </div>
  );
}
