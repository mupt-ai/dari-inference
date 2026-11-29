import { createClient, type SupabaseClient } from "@supabase/supabase-js";

import { API_URL } from "@/lib/env";

type AuthConfig = {
  supabase_url: string;
  supabase_publishable_key: string;
  providers: string[];
  web_app_url?: string | null;
};

let clientPromise: Promise<SupabaseClient> | null = null;

async function fetchAuthConfig(): Promise<AuthConfig> {
  const resp = await fetch(`${API_URL}/v1/auth/config`, {
    headers: { Accept: "application/json" },
  });
  if (!resp.ok) {
    throw new Error(
      `Failed to fetch auth config: ${resp.status} ${resp.statusText}`
    );
  }
  return (await resp.json()) as AuthConfig;
}

export function getSupabaseClient(): Promise<SupabaseClient> {
  if (clientPromise) return clientPromise;
  clientPromise = fetchAuthConfig()
    .then((cfg) =>
      createClient(cfg.supabase_url, cfg.supabase_publishable_key, {
        auth: {
          flowType: "pkce",
          detectSessionInUrl: true,
          persistSession: true,
          autoRefreshToken: true,
        },
      })
    )
    .catch((error) => {
      clientPromise = null;
      throw error;
    });
  return clientPromise;
}

export function resetSupabaseClient(): void {
  clientPromise = null;
}

export async function signInWithGoogle(
  redirectTo: string,
  codeChallenge?: string
) {
  if (codeChallenge) {
    window.location.assign(
      buildSupabasePkceAuthorizeUrl(
        await fetchAuthConfig(),
        "google",
        redirectTo,
        codeChallenge
      )
    );
    return;
  }

  const client = await getSupabaseClient();
  const { error } = await client.auth.signInWithOAuth({
    provider: "google",
    options: { redirectTo },
  });
  if (error) throw error;
}

export async function signInWithMagicLink(
  email: string,
  redirectTo: string,
  codeChallenge?: string
) {
  if (codeChallenge) {
    await sendPkceMagicLink(
      await fetchAuthConfig(),
      email,
      redirectTo,
      codeChallenge
    );
    return;
  }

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

/** Texts a sign-in code; `phone` is E.164, like +15551234567. */
export async function sendPhoneCode(phone: string) {
  const client = await getSupabaseClient();
  const { error } = await client.auth.signInWithOtp({
    phone,
    options: { shouldCreateUser: true },
  });
  if (error) throw error;
}

/** Checks a texted code and, when it is right, signs this browser in. */
export async function verifyPhoneCode(phone: string, token: string) {
  const client = await getSupabaseClient();
  const { error } = await client.auth.verifyOtp({ phone, token, type: "sms" });
  if (error) throw error;
}

/** Adds an email to the signed-in account; Supabase emails a confirmation link. */
export async function addEmail(email: string) {
  const client = await getSupabaseClient();
  const { error } = await client.auth.updateUser(
    { email },
    { emailRedirectTo: `${window.location.origin}/settings` }
  );
  if (error) throw error;
}

/** Texts a code to add `phone` (E.164) to the signed-in account. */
export async function addPhone(phone: string) {
  const client = await getSupabaseClient();
  const { error } = await client.auth.updateUser({ phone });
  if (error) throw error;
}

/** Checks the code `addPhone` texted; the session then carries the phone. */
export async function verifyAddedPhone(phone: string, token: string) {
  const client = await getSupabaseClient();
  const { error } = await client.auth.verifyOtp({
    phone,
    token,
    type: "phone_change",
  });
  if (error) throw error;
}

export async function signOut() {
  const client = await getSupabaseClient();
  await client.auth.signOut();
}

function buildSupabasePkceAuthorizeUrl(
  cfg: AuthConfig,
  provider: string,
  redirectTo: string,
  codeChallenge: string
): string {
  const url = new URL(`${cfg.supabase_url}/auth/v1/authorize`);
  url.searchParams.set("provider", provider);
  url.searchParams.set("redirect_to", redirectTo);
  url.searchParams.set("code_challenge", codeChallenge);
  url.searchParams.set("code_challenge_method", "S256");
  url.searchParams.set("flow_type", "pkce");
  return url.toString();
}

async function sendPkceMagicLink(
  cfg: AuthConfig,
  email: string,
  redirectTo: string,
  codeChallenge: string
): Promise<void> {
  const url = new URL(`${cfg.supabase_url}/auth/v1/otp`);
  url.searchParams.set("redirect_to", redirectTo);
  const resp = await fetch(url.toString(), {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      apikey: cfg.supabase_publishable_key,
    },
    body: JSON.stringify({
      email,
      create_user: true,
      code_challenge: codeChallenge,
      code_challenge_method: "S256",
    }),
  });
  if (!resp.ok) {
    const detail = (await resp.text()).trim() || resp.statusText;
    throw new Error(`Failed to send magic link: ${resp.status} ${detail}`);
  }
}
