import { useEffect, useState } from "react";

import { AuthStatus } from "@/components/AuthStatus";
import { bootstrapUser } from "@/lib/auth";
import { linkSignInUrl } from "@/lib/link";
import { errorMessage } from "@/lib/utils";

/**
 * Where the Dari Link pages send a user to sign in with Dari: once signed in
 * here, they go back to the Link pages with a ticket for the pages' state,
 * and Link shows the plans their account has.
 */
export default function LinkSignIn() {
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const state = params.get("state");
    const next = params.get("next");
    if (!state || !next) {
      setError("This sign-in link is incomplete. Open Dari Link from the app again.");
      return;
    }
    // A user who just signed up has no Dari account until it is bootstrapped.
    bootstrapUser()
      .then(() => linkSignInUrl(state, next))
      .then((url) => window.location.replace(url))
      .catch((e) => setError(errorMessage(e)));
  }, []);

  return <AuthStatus message="Signing In To Dari Link…" error={error} />;
}
