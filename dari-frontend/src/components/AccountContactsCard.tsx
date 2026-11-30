import { useState, type FormEvent } from "react";

import { HelpTooltip } from "@/components/EvalFormSections";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { PhoneInput } from "@/components/PhoneInput";
import { Input } from "@/components/ui/input";
import type { BootstrappedUser } from "@/lib/auth";
import { addEmail, addPhone, verifyAddedPhone } from "@/lib/supabase";
import { defaultCountry, toE164 } from "@/lib/phone";
import { errorMessage } from "@/lib/utils";

type Kind = "email" | "phone";
type Step = "enter" | "code" | "sent";

/** Shows the account's email and phone, and adds whichever is missing. */
export function AccountContactsCard({ user }: { user: BootstrappedUser }) {
  const [adding, setAdding] = useState<Kind | null>(null);
  const [step, setStep] = useState<Step>("enter");
  const [value, setValue] = useState("");
  const [code, setCode] = useState("");
  const [country, setCountry] = useState(defaultCountry);
  const [sentTo, setSentTo] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const start = (kind: Kind | null) => {
    setAdding(kind);
    setStep("enter");
    setValue("");
    setCode("");
    setError(null);
  };

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (adding === "email") {
        await addEmail(value.trim());
        setStep("sent");
      } else if (step === "enter") {
        const number = toE164(country, value);
        if (!number) throw new Error("Enter a valid phone number.");
        await addPhone(number);
        setSentTo(number);
        setStep("code");
      } else {
        await verifyAddedPhone(sentTo, code.trim());
        // Reloading re-bootstraps, which records the phone on the account.
        window.location.reload();
      }
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  const form = (kind: Kind) => {
    if (step === "sent") {
      return (
        <p className="text-muted-foreground">
          We sent a link to {value.trim()}. Open it to add this email.{" "}
          <button type="button" className="text-foreground underline" onClick={() => start(null)}>
            Done
          </button>
        </p>
      );
    }
    const enteringCode = step === "code";
    return (
      <form onSubmit={submit} className="flex flex-col gap-2">
        {enteringCode && (
          <p className="text-muted-foreground">
            Enter the code we texted to {sentTo}.{" "}
            <button type="button" className="text-foreground underline" onClick={() => start("phone")}>
              Change Number
            </button>
          </p>
        )}
        <div className="flex gap-2">
          {enteringCode ? (
            <Input
              key="code"
              aria-label="Code"
              inputMode="numeric"
              autoComplete="one-time-code"
              placeholder="123456"
              value={code}
              onChange={(e) => setCode(e.target.value)}
              disabled={busy}
              autoFocus
              required
              className="h-8 max-w-48"
            />
          ) : kind === "phone" ? (
            <PhoneInput
              country={country}
              onCountryChange={setCountry}
              value={value}
              onChange={setValue}
              disabled={busy}
              autoFocus
              className="h-8 max-w-72"
            />
          ) : (
            <Input
              key="value"
              aria-label={kind === "email" ? "Email" : "Phone Number"}
              type={kind === "email" ? "email" : "tel"}
              autoComplete={kind === "email" ? "email" : "tel"}
              placeholder={kind === "email" ? "you@example.com" : "+1 555 123 4567"}
              value={value}
              onChange={(e) => setValue(e.target.value)}
              disabled={busy}
              autoFocus
              required
              className="h-8 max-w-64"
            />
          )}
          <Button type="submit" size="sm" disabled={busy}>
            {busy ? "…" : kind === "email" ? "Send Link" : enteringCode ? "Verify" : "Send Code"}
          </Button>
          <Button type="button" variant="ghost" size="sm" disabled={busy} onClick={() => start(null)}>
            Cancel
          </Button>
        </div>
        {error && (
          <p role="alert" className="text-destructive-foreground">
            {error}
          </p>
        )}
      </form>
    );
  };

  const row = (label: string, current: string | null, kind: Kind) => (
    <div className="grid items-center gap-1 px-4 py-3 sm:grid-cols-[8rem_1fr] sm:px-5">
      <dt className="text-faint">{label}</dt>
      <dd className="min-w-0 text-foreground">
        {current ? (
          <span className="block truncate">{current}</span>
        ) : adding === kind ? (
          form(kind)
        ) : (
          <button
            type="button"
            className="text-muted-foreground hover:text-foreground"
            onClick={() => start(kind)}
          >
            + Add {label}
          </button>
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
      <CardContent className="p-0">
        <dl className="divide-y divide-border border-t border-border text-xs">
          {row("Email", user.email, "email")}
          {row("Phone Number", user.phone, "phone")}
        </dl>
      </CardContent>
    </Card>
  );
}
