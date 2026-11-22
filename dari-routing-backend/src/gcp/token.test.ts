import { afterEach, expect, setSystemTime, test } from "bun:test";

import { gcpAccessToken, resetGcpAccessTokenForTests } from "./token";

const originalFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = originalFetch;
  setSystemTime();
  resetGcpAccessTokenForTests();
});

test("one metadata token serves until a minute before it expires", async () => {
  let issued = 0;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    expect(String(input)).toBe(
      "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token",
    );
    expect(new Headers(init?.headers).get("metadata-flavor")).toBe("Google");
    issued += 1;
    return Response.json({ access_token: `tok${issued}`, expires_in: 3600 });
  }) as typeof fetch;

  setSystemTime(new Date("2026-01-01T00:00:00Z"));
  expect(await Promise.all([gcpAccessToken(), gcpAccessToken()])).toEqual(["tok1", "tok1"]);
  setSystemTime(new Date("2026-01-01T00:58:59Z"));
  expect(await gcpAccessToken()).toBe("tok1");
  setSystemTime(new Date("2026-01-01T00:59:00Z"));
  expect(await gcpAccessToken()).toBe("tok2");
});
