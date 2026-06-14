import { errorMessage } from "@/lib/utils";

const STORAGE_KEY = "dari.pendingCliLogin";
const PENDING_TTL_MS = 10 * 60 * 1000;

export type PendingCliLogin = {
  callback: string;
  state: string;
  codeChallenge: string;
  expiresAt: number;
};

export function capturePendingCliLoginFromSearch(search: string): PendingCliLogin | null {
  const params = new URLSearchParams(search);
  const callback = params.get("cli_callback");
  const state = params.get("cli_state");
  const codeChallenge = params.get("cli_code_challenge");
  if (!callback && !state && !codeChallenge) return null;
  if (!callback || !state || !codeChallenge) {
    throw new Error("CLI login URL is missing callback, state, or code challenge.");
  }
  if (!isLoopbackCallback(callback)) {
    throw new Error("CLI login callback must use a loopback http:// address.");
  }
  const pending: PendingCliLogin = {
    callback,
    state,
    codeChallenge,
    expiresAt: Date.now() + PENDING_TTL_MS,
  };
  localStorage.setItem(STORAGE_KEY, JSON.stringify(pending));
  return pending;
}

export function getPendingCliLogin(): PendingCliLogin | null {
  const raw = localStorage.getItem(STORAGE_KEY);
  if (!raw) return null;
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch (error) {
    clearPendingCliLogin();
    throw new Error(
      `Stored CLI login state is invalid JSON: ${errorMessage(error)}`
    );
  }
  if (!isPendingCliLogin(parsed)) {
    clearPendingCliLogin();
    return null;
  }
  return parsed;
}

function isPendingCliLogin(value: unknown): value is PendingCliLogin {
  if (!value || typeof value !== "object") return false;
  const parsed = value as Record<string, unknown>;

  return (
    typeof parsed.callback === "string" &&
    typeof parsed.state === "string" &&
    typeof parsed.codeChallenge === "string" &&
    typeof parsed.expiresAt === "number" &&
    Number.isFinite(parsed.expiresAt) &&
    parsed.expiresAt > Date.now() &&
    isLoopbackCallback(parsed.callback)
  );
}

export function clearPendingCliLogin() {
  localStorage.removeItem(STORAGE_KEY);
}

export function buildCliCallbackUrl(
  pending: PendingCliLogin,
  code: string
): string {
  const url = new URL(pending.callback);
  url.searchParams.set("code", code);
  url.searchParams.set("state", pending.state);
  return url.toString();
}

export function buildCliCallbackErrorUrl(
  pending: PendingCliLogin,
  message: string
): string {
  const url = new URL(pending.callback);
  url.searchParams.set("error", "cli_login_misconfigured");
  url.searchParams.set("error_description", message);
  url.searchParams.set("state", pending.state);
  return url.toString();
}

function isLoopbackCallback(raw: string): boolean {
  try {
    const url = new URL(raw);
    const hostname = url.hostname.toLowerCase();
    const normalizedHostname =
      hostname.startsWith("[") && hostname.endsWith("]")
        ? hostname.slice(1, -1)
        : hostname;
    return (
      url.protocol === "http:" &&
      Boolean(url.port) &&
      url.pathname === "/callback" &&
      (normalizedHostname === "127.0.0.1" ||
        normalizedHostname === "localhost" ||
        normalizedHostname === "::1")
    );
  } catch {
    return false;
  }
}
