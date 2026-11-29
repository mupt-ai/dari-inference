import { HttpError } from "@mupt-ai/dari-gateway/http/errors";
import type { LinkPhoneSignIn } from "@mupt-ai/dari-gateway/platform/platform";

type Env = Record<string, string | undefined>;
type Fetch = (url: string, init: RequestInit) => Promise<Response>;

const TIMEOUT_MS = 10_000;

/**
 * Link's sign-in by text message on hosted Dari. Supabase texts and checks the
 * code, as it does for the app's phone sign-in, and the control plane finds or
 * makes the number's Dari user, whose ID is the Link subject.
 */
export function hostedLinkPhone(env: Env = process.env, fetcher: Fetch = (url, init) => fetch(url, init)): LinkPhoneSignIn {
  const supabase = async (path: string, body: unknown): Promise<Response> => {
    const base = required(env, "SUPABASE_URL").replace(/\/+$/, "");
    return fetcher(`${base}/auth/v1/${path}`, {
      method: "POST",
      headers: { apikey: required(env, "SUPABASE_PUBLISHABLE_KEY"), "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
  };

  return {
    captchaSiteKey: () => env.DARI_LINK_TURNSTILE_SITE_KEY?.trim() || null,

    // Google's load balancer appends "<client>, <load balancer>" to
    // X-Forwarded-For; anything before those the client wrote itself.
    callerAddress: (request) => request.headers.get("x-forwarded-for")?.split(",").map((hop) => hop.trim()).at(-2) || null,

    async sendCode(phone, captchaToken) {
      const response = await supabase("otp", {
        phone,
        create_user: true,
        ...(captchaToken === undefined ? {} : { gotrue_meta_security: { captcha_token: captchaToken } }),
      });
      if (response.ok) return;
      if (response.status === 429) throw tooMany();
      if (response.status < 500) throw new HttpError(400, "We couldn't text that number. Check it and try again.", "invalid_request_error");
      throw failed(`Supabase /otp answered ${response.status}.`);
    },

    async verifyCode(phone, code) {
      const response = await supabase("verify", { type: "sms", phone, token: code });
      if (response.status === 429) throw tooMany();
      if (!response.ok && response.status < 500) {
        throw new HttpError(400, "That code is wrong or has expired.", "invalid_request_error");
      }
      if (!response.ok) throw failed(`Supabase /verify answered ${response.status}.`);
      const body = (await response.json()) as { user?: { id?: unknown } };
      const supabaseUserId = body.user?.id;
      if (typeof supabaseUserId !== "string" || !supabaseUserId) throw failed("Supabase /verify returned no user.");

      const api = required(env, "DARI_API_URL").replace(/\/+$/, "");
      const user = await fetcher(`${api}/internal/link/phone-users`, {
        method: "POST",
        headers: { "X-Dari-Internal-Token": required(env, "DARI_ROUTING_INTERNAL_TOKEN"), "Content-Type": "application/json" },
        body: JSON.stringify({ supabase_user_id: supabaseUserId, phone }),
        signal: AbortSignal.timeout(TIMEOUT_MS),
      });
      if (!user.ok) throw failed(`The control plane's /internal/link/phone-users answered ${user.status}.`);
      const { user_id: userId } = (await user.json()) as { user_id?: unknown };
      if (typeof userId !== "string" || !userId) throw failed("The control plane returned no user.");
      return userId;
    },
  };
}

function required(env: Env, name: string): string {
  const value = env[name]?.trim();
  if (!value) throw new HttpError(503, `${name} is not configured.`, "link_not_configured");
  return value;
}

function tooMany(): HttpError {
  return new HttpError(429, "Too many codes. Wait a minute and try again.", "rate_limit_error");
}

function failed(reason: string): HttpError {
  console.error(`Dari Link phone sign-in failed: ${reason}`);
  return new HttpError(502, "Dari Link request failed.", "link_backend_failed");
}
