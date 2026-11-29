import { type FormEvent, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";

import { Button } from "@/components/ui/button";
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
import { errorMessage } from "@/lib/utils";

export default function Login() {
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [phone, setPhone] = useState("");
  const [code, setCode] = useState("");
  const [codeSentTo, setCodeSentTo] = useState<string | null>(null);
  const [busy, setBusy] = useState<"google" | "email" | "phone" | null>(
    null
  );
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

  const handleGoogleSignIn = async () => {
    setError(null);
    setMessage(null);
    setBusy("google");
    try {
      if (!cliLogin) startLogin(next);
      await signInWithGoogle(redirectTo, cliLogin?.codeChallenge);
    } catch (e) {
      setBusy(null);
      setError(errorMessage(e));
    }
  };

  const handleMagicLink = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmedEmail = email.trim();
    if (!trimmedEmail) {
      setError("Enter your email address.");
      return;
    }
    setError(null);
    setMessage(null);
    setBusy("email");
    try {
      if (!cliLogin) startLogin(next);
      await signInWithMagicLink(
        trimmedEmail,
        redirectTo,
        cliLogin?.codeChallenge
      );
      setMessage("Check your email for a Dari sign-in link.");
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(null);
    }
  };

  const handlePhone = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);
    setMessage(null);
    if (codeSentTo === null) {
      const number = e164(phone);
      if (!number) {
        setError("Enter your phone number with its country code, like +1 555 123 4567.");
        return;
      }
      setBusy("phone");
      try {
        await sendPhoneCode(number);
        setCodeSentTo(number);
        setMessage(`We texted a code to ${number}.`);
      } catch (e) {
        setError(errorMessage(e));
      } finally {
        setBusy(null);
      }
      return;
    }
    if (!/^\d{6}$/.test(code.trim())) {
      setError("Enter the 6-digit code we texted you.");
      return;
    }
    setBusy("phone");
    try {
      await verifyPhoneCode(codeSentTo, code.trim());
      navigate(next, { replace: true });
    } catch (e) {
      setBusy(null);
      setError(errorMessage(e));
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-background px-6 py-12">
      <div className="w-full max-w-sm">
        <div className="mb-8 flex items-center justify-center gap-2.5 font-wordmark text-lg font-medium tracking-[-0.01em]">
          <img src="/logo-mark.svg" alt="" width={28} height={28} />
          dari.dev
        </div>

        <div className="border border-border bg-card p-8">
          {cliLogin || next.startsWith("/link/") ? (
            <p className="mb-6 text-sm text-muted-foreground">
              {cliLogin
                ? "Complete your Dari CLI login."
                : "Connect your AI subscriptions with Dari Link."}
            </p>
          ) : null}

          <Button
            className="w-full"
            onClick={handleGoogleSignIn}
            disabled={busy !== null}
          >
            {busy === "google" ? "Redirecting…" : "Continue With Google"}
          </Button>

          <div className="my-5 flex items-center gap-3 text-xs text-muted-foreground">
            <div className="h-px flex-1 bg-border" />
            <span>Or</span>
            <div className="h-px flex-1 bg-border" />
          </div>

          <form onSubmit={handleMagicLink} className="space-y-4">
            <div className="space-y-2">
              <label
                className="block text-[13px] font-medium text-foreground"
                htmlFor="email"
              >
                Email
              </label>
              <Input
                id="email"
                type="email"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                placeholder="you@example.com"
                disabled={busy !== null}
                autoComplete="email"
              />
            </div>
            <Button
              className="w-full"
              type="submit"
              variant="outline"
              disabled={busy !== null}
            >
              {busy === "email" ? "Sending…" : "Email Me A Magic Link"}
            </Button>
          </form>

          {/* The CLI's login finishes with a PKCE code, which a texted code never yields. */}
          {cliLogin ? null : (
            <form onSubmit={handlePhone} className="mt-4 space-y-4">
              <div className="space-y-2">
                <label
                  className="block text-[13px] font-medium text-foreground"
                  htmlFor={codeSentTo === null ? "phone" : "code"}
                >
                  {codeSentTo === null ? "Phone" : "Code"}
                </label>
                {codeSentTo === null ? (
                  <Input
                    id="phone"
                    type="tel"
                    value={phone}
                    onChange={(event) => setPhone(event.target.value)}
                    placeholder="+1 555 123 4567"
                    disabled={busy !== null}
                    autoComplete="tel"
                  />
                ) : (
                  <Input
                    id="code"
                    inputMode="numeric"
                    value={code}
                    onChange={(event) => setCode(event.target.value)}
                    placeholder="123456"
                    maxLength={6}
                    disabled={busy !== null}
                    autoComplete="one-time-code"
                  />
                )}
              </div>
              <Button
                className="w-full"
                type="submit"
                variant="outline"
                disabled={busy !== null}
              >
                {busy === "phone"
                  ? codeSentTo === null
                    ? "Sending…"
                    : "Checking…"
                  : codeSentTo === null
                    ? "Text Me A Code"
                    : "Sign In"}
              </Button>
              {codeSentTo === null ? null : (
                <button
                  type="button"
                  className="w-full text-[13px] text-muted-foreground hover:text-foreground"
                  onClick={() => {
                    setCodeSentTo(null);
                    setCode("");
                    setMessage(null);
                  }}
                  disabled={busy !== null}
                >
                  Use A Different Number
                </button>
              )}
            </form>
          )}

          {message ? (
            <div className="mt-5 rounded-md border border-border bg-muted/40 px-3 py-2.5 text-[13px] text-muted-foreground">
              {message}
            </div>
          ) : null}
          {error ? (
            <div className="mt-5 rounded-md border border-destructive/30 bg-destructive/10 px-3 py-2.5 text-[13px] text-destructive-foreground">
              {error}
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
}

/** `+1 (555) 123-4567` → `+15551234567`; null unless it is E.164. */
function e164(input: string): string | null {
  const number = input.replace(/[\s().-]/g, "");
  return /^\+[1-9]\d{6,14}$/.test(number) ? number : null;
}
