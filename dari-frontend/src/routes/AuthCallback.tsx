import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";

import {
  buildCliCallbackErrorUrl,
  buildCliCallbackUrl,
  clearPendingCliLogin,
  getPendingCliLogin,
} from "@/lib/cliAuth";
import { getSupabaseClient } from "@/lib/supabase";
import { errorMessage } from "@/lib/utils";

export default function AuthCallback() {
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState("Signing In…");

  useEffect(() => {
    let cancelled = false;

    (async () => {
      try {
        const params = new URLSearchParams(window.location.search);
        const isCliCallback = params.get("cli_login") === "1";
        const pendingCliLogin = isCliCallback ? getPendingCliLogin() : null;
        if (!isCliCallback) {
          clearPendingCliLogin();
        }
        if (isCliCallback) {
          setMessage("Completing CLI Login…");
          if (!pendingCliLogin) {
            setError("CLI login state expired. Run `dari auth login` again.");
            return;
          }
          const authError =
            params.get("error_description") ?? params.get("error");
          const authCode = params.get("code");
          clearPendingCliLogin();
          if (authError) {
            window.location.assign(
              buildCliCallbackErrorUrl(pendingCliLogin, authError)
            );
            return;
          }
          if (!authCode) {
            window.location.assign(
              buildCliCallbackErrorUrl(
                pendingCliLogin,
                "Supabase did not return an auth code for the CLI login."
              )
            );
            return;
          }
          window.location.assign(buildCliCallbackUrl(pendingCliLogin, authCode));
          return;
        }

        const client = await getSupabaseClient();
        // supabase-js with detectSessionInUrl:true consumes ?code / #access_token
        // automatically on getSession(). Wait for it and redirect.
        const { data, error: sbError } = await client.auth.getSession();
        if (cancelled) return;
        if (sbError) {
          setError(sbError.message);
          return;
        }
        if (!data.session) {
          navigate("/login", { replace: true });
          return;
        }

        const next = window.sessionStorage.getItem("dari.loginNext");
        window.sessionStorage.removeItem("dari.loginNext");
        navigate(next && next.startsWith("/") ? next : "/", { replace: true });
      } catch (e) {
        if (cancelled) return;
        setError(errorMessage(e));
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [navigate]);

  if (error) {
    return (
      <div className="flex min-h-screen items-center justify-center px-6">
        <div className="max-w-md rounded-md border border-destructive/50 bg-destructive/10 p-6 text-sm">
          <div className="mb-2 font-medium">Sign-In Failed</div>
          <div className="text-destructive-foreground">{error}</div>
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-screen items-center justify-center text-muted-foreground">
      {message}
    </div>
  );
}
