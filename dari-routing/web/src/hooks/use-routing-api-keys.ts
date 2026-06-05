import { useEffect, useState } from "react";

import {
  createApiKey,
  listApiKeys,
  revokeApiKey,
  type IssuedRoutingApiKey,
  type RoutingApiKey,
} from "@/lib/auth";

export type RoutingApiKeysState = {
  keys: RoutingApiKey[] | null;
  error: string | null;
  createKey: (label: string) => Promise<IssuedRoutingApiKey>;
  revokeKey: (apiKeyId: string) => Promise<RoutingApiKey>;
};

export function useRoutingApiKeys(): RoutingApiKeysState {
  const [keys, setKeys] = useState<RoutingApiKey[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    listApiKeys()
      .then((items) => {
        if (!cancelled) setKeys(items);
      })
      .catch((caught) => {
        if (!cancelled) {
          setError(caught instanceof Error ? caught.message : String(caught));
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const createKey = async (label: string): Promise<IssuedRoutingApiKey> => {
    const result = await createApiKey(label);
    setKeys((previous) => (previous ? [result, ...previous] : [result]));
    return result;
  };

  const revokeKey = async (apiKeyId: string): Promise<RoutingApiKey> => {
    const revoked = await revokeApiKey(apiKeyId);
    setKeys((previous) =>
      previous
        ? previous.map((key) => (key.id === revoked.id ? revoked : key))
        : previous
    );
    return revoked;
  };

  return { keys, error, createKey, revokeKey };
}
