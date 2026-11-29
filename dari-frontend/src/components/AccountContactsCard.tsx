import { useState, type FormEvent } from "react";

import { HelpTooltip } from "@/components/EvalFormSections";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import type { BootstrappedUser } from "@/lib/auth";
import { addEmail, addPhone, verifyAddedPhone } from "@/lib/supabase";
import { errorMessage } from "@/lib/utils";

type Adding =
  | { kind: "email"; sent: boolean }
  | { kind: "phone"; sent: boolean }
  | null;

/** Shows the account's email and phone, and adds whichever is missing. */
export function AccountContactsCard({ user }: { user: BootstrappedUser }) {
  const [adding, setAdding] = useState<Adding>(null);
  const [value, setValue] = useState("");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const start = (kind: "email" | "phone") => {
    setAdding({ kind, sent: false });
    setValue("");
    setCode("");
    setError(null);
  };

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!adding) return;
    setBusy(true);
    setError(null);
    try {
      if (adding.kind === "email") {
        await addEmail(value.trim());
        setAdding({ kind: "email", sent: true });
      } else if (!adding.sent) {
        await addPhone(value.trim());
        setAdding({ kind: "phone", sent: true });
      } else {
        await verifyAddedPhone(value.trim(), code.trim());
        // Reloading re-bootstraps, which records the phone on the account.
        window.location.reload();
      }
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  const row = (label: string, current: string | null, kind: "email" | "phone") => (
    <div className="flex items-center justify-between gap-3">
      <dt className="text-faint">{label}</dt>
      <dd className="text-foreground">
        {current ?? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => start(kind)}
          >
            {kind === "email" ? "Add Email" : "Add Phone Number"}
          </Button>
        )}
      </dd>
    </div>
  );

  return (
    <Card>
      <CardHeader>
        <CardTitle className="inline-flex items-center gap-1.5">
          Account
          <HelpTooltip label="About Account">
            Sign in with either one. Add the other so both reach this account.
          </HelpTooltip>
        </CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <dl className="flex flex-col gap-2 text-sm">
          {row("Email", user.email, "email")}
          {row("Phone Number", user.phone, "phone")}
        </dl>
        {adding?.kind === "email" && adding.sent ? (
          <p className="text-sm text-muted-foreground">
            Confirmation link sent to {value.trim()}. Open it to add the email.
          </p>
        ) : adding ? (
          <form onSubmit={submit} className="flex flex-col gap-3 md:flex-row">
            <Input
              aria-label={adding.kind === "email" ? "Email" : "Phone Number"}
              type={adding.kind === "email" ? "email" : "tel"}
              placeholder={
                adding.kind === "email" ? "you@example.com" : "+15551234567"
              }
              value={value}
              onChange={(e) => setValue(e.target.value)}
              disabled={busy || adding.sent}
              required
            />
            {adding.sent && (
              <Input
                aria-label="Code"
                inputMode="numeric"
                autoComplete="one-time-code"
                placeholder="Code"
                value={code}
                onChange={(e) => setCode(e.target.value)}
                disabled={busy}
                required
              />
            )}
            <Button type="submit" disabled={busy}>
              {adding.kind === "email"
                ? "Send Link"
                : adding.sent
                  ? "Verify"
                  : "Send Code"}
            </Button>
          </form>
        ) : null}
        {error && <p className="text-sm text-destructive-foreground">{error}</p>}
      </CardContent>
    </Card>
  );
}
