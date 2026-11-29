import { expect, test } from "bun:test";
import { HttpError } from "@mupt-ai/dari-gateway/http/errors";

import { hostedLinkPhone } from "./hosted_link_phone";

const ENV = {
  SUPABASE_URL: "https://auth.dari.test/",
  SUPABASE_PUBLISHABLE_KEY: "sb_publishable",
  DARI_API_URL: "https://api.dari.test",
  DARI_ROUTING_INTERNAL_TOKEN: "internal",
  DARI_LINK_TURNSTILE_SITE_KEY: "0x4AAA",
};

type Call = { url: string; headers: Record<string, string>; body: unknown };

// Each request takes the next answer, in order.
function server(...answers: Array<[number, unknown]>) {
  const calls: Call[] = [];
  const fetcher = async (url: string, init: RequestInit) => {
    calls.push({ url, headers: init.headers as Record<string, string>, body: JSON.parse(String(init.body)) });
    const [status, body] = answers.shift()!;
    return Response.json(body, { status });
  };
  return { calls, fetcher };
}

async function refusal(promise: Promise<unknown>): Promise<HttpError> {
  const error = await promise.catch((caught: unknown) => caught);
  expect(error).toBeInstanceOf(HttpError);
  return error as HttpError;
}

test("sending a code asks Supabase to text it, with the captcha answer", async () => {
  const { calls, fetcher } = server([200, {}]);
  await hostedLinkPhone(ENV, fetcher).sendCode("+15551234567", "turnstile-token");
  expect(calls).toEqual([{
    url: "https://auth.dari.test/auth/v1/otp",
    headers: { apikey: "sb_publishable", "Content-Type": "application/json" },
    body: { phone: "+15551234567", create_user: true, gotrue_meta_security: { captcha_token: "turnstile-token" } },
  }]);
});

test("a verified code finds or makes the number's Dari user, whose ID is the subject", async () => {
  const { calls, fetcher } = server([200, { access_token: "jwt", user: { id: "sb_1", phone: "15551234567" } }], [200, { user_id: "usr_1" }]);
  expect(await hostedLinkPhone(ENV, fetcher).verifyCode("+15551234567", "123456")).toBe("usr_1");
  expect(calls).toEqual([
    {
      url: "https://auth.dari.test/auth/v1/verify",
      headers: { apikey: "sb_publishable", "Content-Type": "application/json" },
      body: { type: "sms", phone: "+15551234567", token: "123456" },
    },
    {
      url: "https://api.dari.test/internal/link/phone-users",
      headers: { "X-Dari-Internal-Token": "internal", "Content-Type": "application/json" },
      body: { supabase_user_id: "sb_1", phone: "+15551234567" },
    },
  ]);
});

test("Supabase's refusals are messages the page shows; its failures are not", async () => {
  expect((await refusal(hostedLinkPhone(ENV, server([403, { error_code: "otp_expired" }]).fetcher).verifyCode("+15551234567", "000000"))).status).toBe(400);
  expect((await refusal(hostedLinkPhone(ENV, server([429, {}]).fetcher).verifyCode("+15551234567", "000000"))).status).toBe(429);
  expect((await refusal(hostedLinkPhone(ENV, server([400, { error_code: "validation_failed" }]).fetcher).sendCode("+15551234567"))).status).toBe(400);
  expect((await refusal(hostedLinkPhone(ENV, server([429, { error_code: "over_sms_send_rate_limit" }]).fetcher).sendCode("+15551234567"))).status).toBe(429);
  expect((await refusal(hostedLinkPhone(ENV, server([500, {}]).fetcher).sendCode("+15551234567"))).status).toBe(502);
  // The code was right but the control plane could not store the user.
  const stored = server([200, { user: { id: "sb_1" } }], [500, {}]);
  expect((await refusal(hostedLinkPhone(ENV, stored.fetcher).verifyCode("+15551234567", "123456"))).status).toBe(502);
});

test("each setting it needs fails the request when unset; the captcha is optional", async () => {
  for (const name of ["SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY"] as const) {
    const error = await refusal(hostedLinkPhone({ ...ENV, [name]: undefined }, server([200, {}]).fetcher).sendCode("+15551234567"));
    expect([error.status, error.message]).toEqual([503, `${name} is not configured.`]);
  }
  for (const name of ["DARI_API_URL", "DARI_ROUTING_INTERNAL_TOKEN"] as const) {
    const phone = hostedLinkPhone({ ...ENV, [name]: " " }, server([200, { user: { id: "sb_1" } }]).fetcher);
    expect((await refusal(phone.verifyCode("+15551234567", "123456"))).message).toBe(`${name} is not configured.`);
  }
  expect(hostedLinkPhone(ENV).captchaSiteKey()).toBe("0x4AAA");
  expect(hostedLinkPhone({ ...ENV, DARI_LINK_TURNSTILE_SITE_KEY: undefined }).captchaSiteKey()).toBeNull();
});

test("the caller is the address Google's load balancer saw, not one the client wrote", () => {
  const at = (xff?: string) =>
    hostedLinkPhone(ENV).callerAddress(new Request("https://x", { headers: xff ? { "x-forwarded-for": xff } : {} }));
  expect(at("1.1.1.1, 203.0.113.7, 34.1.2.3")).toBe("203.0.113.7");
  expect(at(undefined)).toBeNull();
});
