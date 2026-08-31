import { mkdtemp, readFile, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { getCodexAccessToken, jwtValidityMs } from "./codexAuth.js";

const refreshOpenAICodexToken = vi.hoisted(() => vi.fn());
vi.mock("@earendil-works/pi-ai/oauth", () => ({ refreshOpenAICodexToken }));

function fakeJwt(payload: Record<string, unknown>): string {
  const body = Buffer.from(JSON.stringify(payload)).toString("base64url");
  return `header.${body}.signature`;
}

describe("jwtValidityMs", () => {
  it("measures remaining validity from the exp claim", () => {
    const now = 1_700_000_000_000;
    const token = fakeJwt({ exp: now / 1_000 + 600 });
    expect(jwtValidityMs(token, now)).toBe(600_000);
    expect(jwtValidityMs(token, now + 700_000)).toBeLessThan(0);
  });

  it("treats malformed tokens as expired", () => {
    expect(jwtValidityMs("not-a-jwt")).toBe(0);
    expect(jwtValidityMs(`header.${Buffer.from("junk").toString("base64url")}.sig`)).toBe(0);
    expect(jwtValidityMs(fakeJwt({}))).toBe(0);
  });
});

describe("getCodexAccessToken", () => {
  let authPath: string;

  beforeEach(async () => {
    authPath = join(await mkdtemp(join(tmpdir(), "codex-auth-")), "auth.json");
    vi.stubEnv("OPENAI_CODEX_AUTH_FILE", authPath);
    refreshOpenAICodexToken.mockReset();
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("requires OPENAI_CODEX_AUTH_FILE", async () => {
    vi.stubEnv("OPENAI_CODEX_AUTH_FILE", "");
    await expect(getCodexAccessToken()).rejects.toThrow(/OPENAI_CODEX_AUTH_FILE/);
  });

  it("rejects an auth file without a refresh token", async () => {
    await writeFile(authPath, JSON.stringify({ tokens: { access_token: "a" } }));
    await expect(getCodexAccessToken()).rejects.toThrow(/no refresh token/);
  });

  it("returns the stored access token while it remains valid", async () => {
    const access = fakeJwt({ exp: Date.now() / 1_000 + 3_600 });
    await writeFile(authPath, JSON.stringify({ tokens: { access_token: access, refresh_token: "r1" } }));

    await expect(getCodexAccessToken()).resolves.toBe(access);
    expect(refreshOpenAICodexToken).not.toHaveBeenCalled();
  });

  it("refreshes an expiring token and persists the rotation atomically", async () => {
    const stale = fakeJwt({ exp: Date.now() / 1_000 + 30 });
    await writeFile(
      authPath,
      JSON.stringify({ auth_mode: "chatgpt", tokens: { id_token: "id-1", access_token: stale, refresh_token: "r1" } }),
    );
    refreshOpenAICodexToken.mockResolvedValue({ access: "fresh-access", refresh: "r2", accountId: "acct-9" });

    await expect(getCodexAccessToken()).resolves.toBe("fresh-access");

    expect(refreshOpenAICodexToken).toHaveBeenCalledWith("r1");
    const persisted = JSON.parse(await readFile(authPath, "utf8"));
    expect(persisted.tokens).toEqual({
      id_token: "id-1",
      access_token: "fresh-access",
      refresh_token: "r2",
      account_id: "acct-9",
    });
    expect(persisted.auth_mode).toBe("chatgpt");
    expect(typeof persisted.last_refresh).toBe("string");
  });

  it("keeps the stored account id when the refresh response has none", async () => {
    await writeFile(
      authPath,
      JSON.stringify({ tokens: { access_token: "expired", refresh_token: "r1", account_id: "acct-1" } }),
    );
    refreshOpenAICodexToken.mockResolvedValue({ access: "fresh", refresh: "r2" });

    await expect(getCodexAccessToken()).resolves.toBe("fresh");
    const persisted = JSON.parse(await readFile(authPath, "utf8"));
    expect(persisted.tokens.account_id).toBe("acct-1");
    expect(persisted.tokens.refresh_token).toBe("r2");
  });
});
