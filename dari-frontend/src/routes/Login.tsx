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
  signInWithGoogle,
  signInWithMagicLink,
} from "@/lib/supabase";
import { errorMessage } from "@/lib/utils";

export default function Login() {
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState<"google" | "email" | null>(null);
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

  return (
    <div className="flex min-h-screen items-center justify-center bg-background px-6 py-12">
      <div className="w-full max-w-sm">
        <div className="mb-8 flex items-center justify-center gap-2.5 font-wordmark text-lg font-medium tracking-[-0.01em]">
          <img src="/logo-mark.svg" alt="" width={28} height={28} />
          dari.dev
        </div>

        <div className="border border-border bg-card p-8">
          <div className="mb-6 space-y-1.5">
            <h1 className="text-xl font-medium">Sign In</h1>
            <p className="text-sm text-muted-foreground">
              {cliLogin
                ? "Complete your Dari CLI login."
                : next.startsWith("/link/")
                  ? "Connect your AI subscriptions with Dari Link."
                  : "Manage your Dari routers."}
            </p>
          </div>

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
