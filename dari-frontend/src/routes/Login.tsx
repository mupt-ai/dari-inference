import { type FormEvent, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";

import { Button } from "@/components/ui/button";
import { PhoneInput } from "@/components/PhoneInput";
import { Input } from "@/components/ui/input";
import { loginNext, startLogin } from "@/lib/auth";
import {
  capturePendingCliLoginFromSearch,
  type PendingCliLogin,
} from "@/lib/cliAuth";
import {
  getSupabaseClient,
  sendPhoneCode,
  signInWithGoogle,
  signInWithMagicLink,
  verifyPhoneCode,
} from "@/lib/supabase";
import { defaultCountry, toE164 } from "@/lib/phone";
import { errorMessage } from "@/lib/utils";

type Method = "email" | "phone";
type Step = "enter" | "checkEmail" | "code";

/** `phoneFirst`: a phone number is the way in, Google and email below it. */
export default function Login({ phoneFirst = false }: { phoneFirst?: boolean }) {
  const navigate = useNavigate();
  const [method, setMethod] = useState<Method>(phoneFirst ? "phone" : "email");
  const [step, setStep] = useState<Step>("enter");
  const [value, setValue] = useState("");
  const [code, setCode] = useState("");
  const [country, setCountry] = useState(defaultCountry);
  const [sentTo, setSentTo] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<"google" | "form" | null>(null);
  const [cliLogin, setCliLogin] = useState<PendingCliLogin | null>(null);

  useEffect(() => {
    let cancelled = false;

    (async () => {
      try {
        const pending = capturePendingCliLoginFromSearch(window.location.search);
        if (pending) {
          setCliLogin(pending);
        }

        const client = await getSupabaseClient();
        const { data } = await client.auth.getSession();
        if (cancelled || !data.session || pending) return;
        navigate(loginNext(window.location.search), { replace: true });
      } catch (e) {
        if (cancelled) return;
        setError(errorMessage(e));
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [navigate]);

  const next = loginNext(window.location.search);
  const redirectTo = `${window.location.origin}/auth/callback${cliLogin ? "?cli_login=1" : ""}`;

  const back = () => {
    setStep("enter");
    setCode("");
    setError(null);
  };

  const switchMethod = () => {
    setMethod(method === "email" ? "phone" : "email");
    setValue("");
    setError(null);
  };

  const handleGoogleSignIn = async () => {
    setError(null);
    setBusy("google");
    try {
      if (!cliLogin) startLogin(next);
      await signInWithGoogle(redirectTo, cliLogin?.codeChallenge);
    } catch (e) {
      setBusy(null);
      setError(errorMessage(e));
    }
  };

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);
    if (step === "code") {
      if (!/^\d{6}$/.test(code.trim())) {
        setError("Enter the 6-digit code we texted you.");
        return;
      }
      setBusy("form");
      try {
        await verifyPhoneCode(sentTo, code.trim());
        navigate(next, { replace: true });
      } catch (e) {
        setBusy(null);
        setError(errorMessage(e));
      }
      return;
    }
    const target = method === "email" ? value.trim() : toE164(country, value);
    if (!target) {
      setError(
        method === "email"
          ? "Enter your email address."
          : "Enter a valid phone number."
      );
      return;
    }
    setBusy("form");
    try {
      if (method === "email") {
        if (!cliLogin) startLogin(next);
        await signInWithMagicLink(target, redirectTo, cliLogin?.codeChallenge);
        setStep("checkEmail");
      } else {
        await sendPhoneCode(target);
        setStep("code");
      }
      setSentTo(target);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(null);
    }
  };

  const subtitle = cliLogin
    ? "Complete your Dari CLI login."
    : next.startsWith("/link/")
      ? "Connect your AI subscriptions with Dari Link."
      : null;

  const google = (
    <Button
      variant="outline"
      className="h-10 w-full gap-2"
      onClick={handleGoogleSignIn}
      disabled={busy !== null}
    >
      <GoogleMark />
      {busy === "google" ? "Redirecting…" : "Continue With Google"}
    </Button>
  );
  const divider = (
    <div className="flex items-center gap-3 py-2 text-xs text-muted-foreground">
      <div className="h-px flex-1 bg-border" />
      or
      <div className="h-px flex-1 bg-border" />
    </div>
  );

  return (
    <div className="flex min-h-screen items-center justify-center bg-background px-6 py-12">
      <div className="w-full max-w-[360px]">
        <img src="/logo-mark.svg" alt="dari.dev" width={36} height={36} className="mx-auto mb-6" />

        {step === "enter" ? (
          <>
            <h1 className="text-center text-xl font-semibold tracking-tight text-foreground">
              Sign In to Dari
            </h1>
            {subtitle ? (
              <p className="mt-2 text-center text-sm text-muted-foreground">{subtitle}</p>
            ) : null}

            <div className="mt-8 space-y-3">
              {phoneFirst ? null : google}
              {phoneFirst ? null : divider}
              <form onSubmit={submit} className="space-y-3">
                {method === "email" ? (
                  <Input
                    aria-label="Email"
                    type="email"
                    autoComplete="email"
                    placeholder="Email address"
                    value={value}
                    onChange={(event) => setValue(event.target.value)}
                    disabled={busy !== null}
                    className="h-10"
                  />
                ) : (
                  <PhoneInput
                    country={country}
                    onCountryChange={setCountry}
                    value={value}
                    onChange={setValue}
                    disabled={busy !== null}
                    autoFocus
                    className="h-10"
                  />
                )}
                <Button className="h-10 w-full" type="submit" disabled={busy !== null}>
                  {busy === "form" ? "Sending…" : "Continue"}
                </Button>
              </form>

              {phoneFirst ? divider : null}
              {phoneFirst ? google : null}

              {/* The CLI's login finishes with a PKCE code, which a texted code never yields. */}
              {cliLogin ? null : (
                <button
                  type="button"
                  className="block w-full pt-1 text-center text-[13px] text-muted-foreground hover:text-foreground"
                  onClick={switchMethod}
                  disabled={busy !== null}
                >
                  {method === "email" ? "Use Phone Instead" : "Use Email Instead"}
                </button>
              )}
            </div>
          </>
        ) : step === "checkEmail" ? (
          <div className="text-center">
            <h1 className="text-xl font-semibold tracking-tight text-foreground">Check Your Email</h1>
            <p className="mt-2 text-sm text-muted-foreground">
              We sent a sign-in link to <span className="text-foreground">{sentTo}</span>.
            </p>
            <BackLink onClick={back} label="Use A Different Email" />
          </div>
        ) : (
          <form onSubmit={submit} className="text-center">
            <h1 className="text-xl font-semibold tracking-tight text-foreground">Enter Your Code</h1>
            <p className="mt-2 text-sm text-muted-foreground">
              We texted a 6-digit code to <span className="text-foreground">{sentTo}</span>.
            </p>
            <Input
              aria-label="Code"
              inputMode="numeric"
              autoComplete="one-time-code"
              maxLength={6}
              placeholder="000000"
              value={code}
              onChange={(event) => setCode(event.target.value.replace(/\D/g, ""))}
              disabled={busy !== null}
              autoFocus
              className="mt-8 h-12 text-center font-mono text-lg tracking-[0.5em]"
            />
            <Button className="mt-3 h-10 w-full" type="submit" disabled={busy !== null}>
              {busy === "form" ? "Checking…" : "Sign In"}
            </Button>
            <BackLink onClick={back} label="Use A Different Number" />
          </form>
        )}

        {error ? (
          <p role="alert" className="mt-4 text-center text-[13px] text-destructive-foreground">
            {error}
          </p>
        ) : null}
      </div>
    </div>
  );
}

function BackLink({ onClick, label }: { onClick: () => void; label: string }) {
  return (
    <button
      type="button"
      className="mt-6 text-[13px] text-muted-foreground hover:text-foreground"
      onClick={onClick}
    >
      ← {label}
    </button>
  );
}

function GoogleMark() {
  return (
    <svg width="16" height="16" viewBox="0 0 48 48" aria-hidden="true">
      <path fill="#FFC107" d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z" />
      <path fill="#FF3D00" d="m6.3 14.7 6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z" />
      <path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-8l-6.5 5C9.5 39.6 16.2 44 24 44z" />
      <path fill="#1976D2" d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.4-.4-3.5z" />
    </svg>
  );
}
