import { API_URL } from "@/lib/env";
import { getSupabaseClient } from "@/lib/supabase";

export const CREDIT_REQUIRED_EVENT = "dari:credit-required";

export type CreditRequiredEventDetail = {
  status: 402;
  detail: string;
  path: string;
};

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(`HTTP ${status}: ${detail}`);
    this.status = status;
    this.detail = detail;
  }
}

type RequestOptions = {
  method?: string;
  body?: unknown;
  signal?: AbortSignal;
};

export async function currentAccessToken(): Promise<string | null> {
  const client = await getSupabaseClient();
  const { data } = await client.auth.getSession();
  return data.session?.access_token ?? null;
}

async function refreshAccessToken(): Promise<string | null> {
  const client = await getSupabaseClient();
  const { data, error } = await client.auth.refreshSession();
  if (error) return null;
  return data.session?.access_token ?? null;
}

export async function apiFetch<T>(
  path: string,
  opts: RequestOptions = {}
): Promise<T> {
  const url = `${API_URL}${path}`;
  const method = opts.method ?? "GET";

  const doRequest = async (token: string | null): Promise<Response> => {
    const headers: Record<string, string> = {
      Accept: "application/json",
    };
    if (opts.body !== undefined) {
      headers["Content-Type"] = "application/json";
    }
    if (token) headers.Authorization = `Bearer ${token}`;
    return fetch(url, {
      method,
      headers,
      body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
      signal: opts.signal,
    });
  };

  let token = await currentAccessToken();
  let resp = await doRequest(token);

  if (resp.status === 401 && token) {
    const refreshed = await refreshAccessToken();
    if (refreshed && refreshed !== token) {
      token = refreshed;
      resp = await doRequest(token);
    }
  }

  if (!resp.ok) {
    let detail = resp.statusText;
    try {
      const body = (await resp.json()) as { detail?: string };
      if (body && typeof body.detail === "string") detail = body.detail;
    } catch {
      // response wasn't JSON — keep statusText
    }
    if (resp.status === 402) {
      window.dispatchEvent(
        new CustomEvent<CreditRequiredEventDetail>(CREDIT_REQUIRED_EVENT, {
          detail: { status: 402, detail, path },
        })
      );
    }
    throw new ApiError(resp.status, detail);
  }

  if (resp.status === 204) {
    return undefined as T;
  }
  return (await resp.json()) as T;
}
