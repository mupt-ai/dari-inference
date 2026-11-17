import { useEffect, useState } from "react";

import { AuthStatus } from "@/components/AuthStatus";
import { ROUTING_URL } from "@/lib/env";
import { signOut } from "@/lib/supabase";
import { errorMessage } from "@/lib/utils";

/**
 * Where the Dari Link pages send a user who signs out: it ends their Dari
 * sign-in and returns them to the Link page they came from, so the next
 * sign-in can be another account.
 */
export default function LinkSignOut() {
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const next = new URLSearchParams(window.location.search).get("next");
    // Only back to the Link pages, never to a page someone else names.
    if (!next?.startsWith("/v1/link/")) {
      setError("This sign-out link is incomplete. Open Dari Link from the app again.");
      return;
    }
    signOut()
      .then(() => window.location.replace(`${ROUTING_URL}${next}`))
      .catch((e) => setError(errorMessage(e)));
  }, []);

  return <AuthStatus title="Sign-Out Failed" message="Signing Out Of Dari Link…" error={error} />;
}
