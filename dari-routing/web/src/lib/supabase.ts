import { createClient, type SupabaseClient } from "@supabase/supabase-js";

import { API_URL } from "@/lib/env";

export type AuthProvider = "google" | "email";

export type AuthConfig = {
  supabase_url: string;
  supabase_publishable_key: string;
  providers: AuthProvider[];
};

let configPromise: Promise<AuthConfig> | null = null;
let clientPromise: Promise<SupabaseClient> | null = null;

export async function fetchAuthConfig(): Promise<AuthConfig> {
  const response = await fetch(`${API_URL}/api/v1/auth/config`, {
    headers: { Accept: "application/json" },
  });
  if (!response.ok) {
    throw new Error(
      `Failed to fetch auth config: ${response.status} ${response.statusText}`
    );
  }
  return (await response.json()) as AuthConfig;
}

export function getAuthConfig(): Promise<AuthConfig> {
  if (configPromise) return configPromise;
  configPromise = fetchAuthConfig().catch((error: unknown) => {
    configPromise = null;
    throw error;
  });
  return configPromise;
}

export function getSupabaseClient(): Promise<SupabaseClient> {
  if (clientPromise) return clientPromise;
  clientPromise = getAuthConfig()
    .then((config) =>
      createClient(config.supabase_url, config.supabase_publishable_key, {
        auth: {
          flowType: "pkce",
          detectSessionInUrl: true,
          persistSession: true,
          autoRefreshToken: true,
        },
      })
    )
    .catch((error: unknown) => {
      clientPromise = null;
      throw error;
    });
  return clientPromise;
}

export async function signInWithGoogle(redirectTo: string): Promise<void> {
  const client = await getSupabaseClient();
  const { error } = await client.auth.signInWithOAuth({
    provider: "google",
    options: { redirectTo },
  });
  if (error) throw error;
}

export async function signInWithMagicLink(
  email: string,
  redirectTo: string
): Promise<void> {
  const client = await getSupabaseClient();
  const { error } = await client.auth.signInWithOtp({
    email,
    options: {
      emailRedirectTo: redirectTo,
      shouldCreateUser: true,
    },
  });
  if (error) throw error;
}

export async function signOut(): Promise<void> {
  const client = await getSupabaseClient();
  await client.auth.signOut();
}
