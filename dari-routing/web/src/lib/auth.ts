import { useEffect, useState } from "react";
import type { Session } from "@supabase/supabase-js";

import { apiFetch } from "@/lib/api";
import { getSupabaseClient } from "@/lib/supabase";

export type AuthState =
  | { status: "loading" }
  | { status: "signed_out" }
  | { status: "signed_in"; session: Session };

export function useAuthState(): AuthState {
  const [state, setState] = useState<AuthState>({ status: "loading" });

  useEffect(() => {
    let cancelled = false;
    let unsubscribe: (() => void) | null = null;

    (async () => {
      try {
        const client = await getSupabaseClient();
        const { data } = await client.auth.getSession();
        if (cancelled) return;
        setState(
          data.session
            ? { status: "signed_in", session: data.session }
            : { status: "signed_out" }
        );
        const subscription = client.auth.onAuthStateChange((_event, session) => {
          setState(
            session
              ? { status: "signed_in", session }
              : { status: "signed_out" }
          );
        });
        unsubscribe = () => subscription.data.subscription.unsubscribe();
      } catch {
        if (!cancelled) setState({ status: "signed_out" });
      }
    })();

    return () => {
      cancelled = true;
      if (unsubscribe) unsubscribe();
    };
  }, []);

  return state;
}

export type RoutingApiKey = {
  id: string;
  label: string;
  key_prefix: string;
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
};

export type IssuedRoutingApiKey = RoutingApiKey & { api_key: string };

type ApiKeysResponse = {
  api_keys: RoutingApiKey[];
};

export async function listApiKeys(): Promise<RoutingApiKey[]> {
  const response = await apiFetch<ApiKeysResponse>("/api/v1/api-keys");
  return response.api_keys;
}

export async function createApiKey(
  label: string
): Promise<IssuedRoutingApiKey> {
  return apiFetch<IssuedRoutingApiKey>("/api/v1/api-keys", {
    method: "POST",
    body: { label },
  });
}

export async function revokeApiKey(apiKeyId: string): Promise<RoutingApiKey> {
  return apiFetch<RoutingApiKey>(
    `/api/v1/api-keys/${encodeURIComponent(apiKeyId)}`,
    { method: "DELETE" }
  );
}
