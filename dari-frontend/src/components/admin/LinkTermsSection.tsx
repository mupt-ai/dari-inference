import { useEffect, useState, type FormEvent } from "react";
import { CreditCard } from "lucide-react";

import { HelpTooltip } from "@/components/EvalFormSections";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { updateAdminLinkTerms, type AdminLinkTerms } from "@/lib/admin";
import { errorMessage, formatUsd } from "@/lib/utils";

// An organization's Dari Link terms: its own free users and price, or blank
// for the standard ones.
export function LinkTermsSection({
  organizationId,
  terms,
  disabled,
  onSaved,
}: {
  organizationId: string;
  terms: AdminLinkTerms;
  disabled: boolean;
  onSaved: (terms: AdminLinkTerms) => void;
}) {
  const [freeUsers, setFreeUsers] = useState("");
  const [price, setPrice] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setFreeUsers(terms.free_users_per_month?.toString() ?? "");
    setPrice(
      terms.price_per_user_usd === null ? "" : String(Number(terms.price_per_user_usd)),
    );
  }, [terms]);

  const custom =
    terms.free_users_per_month !== null || terms.price_per_user_usd !== null;

  async function save(next: {
    free_users_per_month: number | null;
    price_per_user_usd: string | null;
  }) {
    setBusy(true);
    setError(null);
    try {
      onSaved(await updateAdminLinkTerms(organizationId, next));
    } catch (reason) {
      setError(errorMessage(reason));
    } finally {
      setBusy(false);
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void save({
      free_users_per_month: freeUsers.trim() === "" ? null : Number(freeUsers),
      price_per_user_usd: price.trim() === "" ? null : price.trim(),
    });
  }

  return (
    <section className="border border-border p-4">
      <div className="mb-3 flex items-center gap-2">
        <CreditCard className="h-4 w-4 text-muted-foreground" />
        <h3 className="inline-flex flex-1 items-center gap-1.5 text-sm font-medium">
          Dari Link
          <HelpTooltip label="About Dari Link Terms">
            What this organization pays each month for users connected to its
            apps. Leave a field blank for the standard terms. Changes apply to
            the next invoice, including this period's users.
          </HelpTooltip>
        </h3>
        <span className="text-xs text-muted-foreground">
          {custom ? "Custom Terms" : "Standard Terms"}
        </span>
      </div>
      <form
        onSubmit={handleSubmit}
        className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] sm:items-end"
      >
        <label className="flex flex-col gap-1.5">
          <span className="text-xs text-faint">Free Users A Month</span>
          <Input
            type="number"
            min={0}
            step={1}
            inputMode="numeric"
            value={freeUsers}
            onChange={(event) => setFreeUsers(event.target.value)}
            placeholder={terms.standard_free_users_per_month.toLocaleString()}
            disabled={disabled || busy}
          />
        </label>
        <label className="flex flex-col gap-1.5">
          <span className="text-xs text-faint">Price Per User (USD)</span>
          <Input
            type="number"
            min={0}
            step="any"
            inputMode="decimal"
            value={price}
            onChange={(event) => setPrice(event.target.value)}
            placeholder={formatUsd(terms.standard_price_per_user_usd, 4).replace("$", "")}
            disabled={disabled || busy}
          />
        </label>
        <div className="flex gap-2">
          {custom ? (
            <Button
              type="button"
              variant="outline"
              disabled={disabled || busy}
              onClick={() =>
                void save({ free_users_per_month: null, price_per_user_usd: null })
              }
            >
              Use Standard
            </Button>
          ) : null}
          <Button type="submit" disabled={disabled || busy}>
            {busy ? "Saving…" : "Save"}
          </Button>
        </div>
      </form>
      {error ? (
        <p className="mt-3 text-[13px] text-destructive">{error}</p>
      ) : null}
    </section>
  );
}
