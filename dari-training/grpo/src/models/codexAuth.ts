import { readFile, rename, writeFile } from "node:fs/promises";

import { refreshOpenAICodexToken } from "@earendil-works/pi-ai/oauth";

import { AsyncMutex } from "../utils/concurrency.js";

// Refresh when less validity than this remains, mirroring pi-ai's own
// minOAuthValidityMs default.
const MIN_TOKEN_VALIDITY_MS = 5 * 60 * 1_000;

/**
 * ChatGPT-subscription (Codex) auth for OpenAI executor models, sharing the
 * Codex CLI's auth.json. Tokens are short-lived, so every model call reads
 * the file fresh and refreshes through the rotation-safe path: the rotated
 * refresh token is persisted atomically back to the same file so the Codex
 * CLI keeps working.
 */
export function codexAuthFilePath(): string | undefined {
  const path = process.env["OPENAI_CODEX_AUTH_FILE"];
  return path === undefined || path.length === 0 ? undefined : path;
}

interface CodexAuthFile {
  auth_mode?: string;
  OPENAI_API_KEY?: string | null;
  tokens?: {
    id_token?: string;
    access_token?: string;
    refresh_token?: string;
    account_id?: string;
  };
  last_refresh?: string;
}

const refreshMutex = new AsyncMutex();

export async function getCodexAccessToken(): Promise<string> {
  const path = codexAuthFilePath();
  if (path === undefined) {
    throw new Error("OPENAI_CODEX_AUTH_FILE is not set; Codex-served OpenAI models need it");
  }
  return await refreshMutex.runExclusive(async () => {
    const auth = JSON.parse(await readFile(path, "utf8")) as CodexAuthFile;
    const accessToken = auth.tokens?.access_token;
    const refreshToken = auth.tokens?.refresh_token;
    if (!refreshToken) {
      throw new Error(`Codex auth file ${path} has no refresh token; run codex login`);
    }
    if (accessToken && jwtValidityMs(accessToken) > MIN_TOKEN_VALIDITY_MS) {
      return accessToken;
    }
    const refreshed = await refreshOpenAICodexToken(refreshToken);
    const updated: CodexAuthFile = {
      ...auth,
      tokens: {
        ...auth.tokens,
        access_token: refreshed.access,
        refresh_token: refreshed.refresh,
        ...(typeof refreshed["accountId"] === "string"
          ? { account_id: refreshed["accountId"] }
          : {}),
      },
      last_refresh: new Date().toISOString(),
    };
    const staging = `${path}.dari-training.tmp`;
    await writeFile(staging, `${JSON.stringify(updated, null, 2)}\n`, { mode: 0o600 });
    await rename(staging, path);
    return refreshed.access;
  });
}

export function jwtValidityMs(token: string, now = Date.now()): number {
  const payload = token.split(".")[1];
  if (payload === undefined) return 0;
  try {
    const decoded = JSON.parse(Buffer.from(payload, "base64url").toString("utf8")) as {
      exp?: number;
    };
    if (typeof decoded.exp !== "number") return 0;
    return decoded.exp * 1_000 - now;
  } catch {
    return 0;
  }
}
