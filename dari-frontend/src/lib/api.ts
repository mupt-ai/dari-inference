import { API_URL, ROUTING_URL } from "@/lib/env";
import { getSupabaseClient } from "@/lib/supabase";

export const CREDIT_REQUIRED_EVENT = "dari:credit-required";

export type CreditRequiredEventDetail = {
  status: 402;
  detail: string;
  path: string;
};

class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.status = status;
    this.detail = detail;
  }
}

type RequestOptions = {
  method?: string;
  body?: unknown;
  signal?: AbortSignal;
};

async function currentAccessToken(): Promise<string | null> {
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

async function authedRequest(
  baseUrl: string,
  path: string,
  buildInit: (token: string | null) => RequestInit
): Promise<Response> {
  const url = `${baseUrl}${path}`;

  let token = await currentAccessToken();
  let resp = await fetch(url, buildInit(token));

  if (resp.status === 401 && token) {
    const refreshed = await refreshAccessToken();
    if (refreshed && refreshed !== token) {
      token = refreshed;
      resp = await fetch(url, buildInit(token));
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

  return resp;
}

export async function apiFetch<T>(
  path: string,
  opts: RequestOptions = {}
): Promise<T> {
  return await fetchJson<T>(API_URL, path, opts);
}

/**
 * Activity (usage, conversations, tools) is served by the routing service,
 * which runs the gateway's own Activity reads, not by the API.
 */
export async function activityFetch<T>(
  path: string,
  opts: RequestOptions = {}
): Promise<T> {
  return await fetchJson<T>(ROUTING_URL, path, opts);
}

/** The routing service's own routes, such as the user's Dari Link grants. */
export async function routingFetch<T>(
  path: string,
  opts: RequestOptions = {}
): Promise<T> {
  return await fetchJson<T>(ROUTING_URL, path, opts);
}

async function fetchJson<T>(
  baseUrl: string,
  path: string,
  opts: RequestOptions
): Promise<T> {
  const resp = await authedRequest(baseUrl, path, (token) => {
    const headers: Record<string, string> = {
      Accept: "application/json",
    };
    if (opts.body !== undefined) {
      headers["Content-Type"] = "application/json";
    }
    if (token) headers.Authorization = `Bearer ${token}`;
    return {
      method: opts.method ?? "GET",
      headers,
      body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
      signal: opts.signal,
    };
  });

  if (resp.status === 204) {
    return undefined as T;
  }
  return (await resp.json()) as T;
}

/** A non-JSON API response's text, such as a router spec's YAML. */
export async function apiFetchText(path: string): Promise<string> {
  const resp = await authedRequest(API_URL, path, (token) => ({
    headers: token ? { Authorization: `Bearer ${token}` } : undefined,
  }));
  return await resp.text();
}

export async function activityFetchBlob(path: string): Promise<Blob> {
  const resp = await authedRequest(ROUTING_URL, path, (token) => ({
    headers: token ? { Authorization: `Bearer ${token}` } : undefined,
  }));
  return await resp.blob();
}
