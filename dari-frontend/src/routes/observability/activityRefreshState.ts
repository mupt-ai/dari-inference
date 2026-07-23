import { useCallback, useLayoutEffect, useRef, useState } from "react";

export type TrackActivityRequest = <T>(
  requestSlot: string,
  requestScopeKey: string,
  request: Promise<T>,
  options?: { joinOnly?: boolean },
) => Promise<T>;

type TrackedRequest = {
  scopeKey: string;
  token: symbol;
  status: "pending" | "succeeded" | "failed";
};

type RefreshGeneration = {
  key: string;
  requests: Map<string, TrackedRequest>;
};

export function useActivityRefreshState(
  generationKey: string,
  timestampScopeKey: string,
): {
  isRefreshing: boolean;
  lastUpdatedAt: number | null;
  trackActivityRequest: TrackActivityRequest;
} {
  const generationRef = useRef<RefreshGeneration>({
    key: generationKey,
    requests: new Map(),
  });
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [lastUpdated, setLastUpdated] = useState<{
    scopeKey: string;
    value: number;
  } | null>(null);

  useLayoutEffect(() => {
    generationRef.current = {
      key: generationKey,
      requests: new Map(),
    };
    setIsRefreshing(false);
  }, [generationKey]);

  const trackActivityRequest = useCallback<TrackActivityRequest>(
    (requestSlot, requestScopeKey, request, options) => {
      const token = Symbol(requestSlot);
      let generation = generationRef.current;
      if (generation.key !== generationKey) {
        generation = {
          key: generationKey,
          requests: new Map(),
        };
        generationRef.current = generation;
      }
      if (options?.joinOnly && !hasPendingRequests(generation)) {
        return request;
      }
      generation.requests.set(requestSlot, {
        scopeKey: requestScopeKey,
        token,
        status: "pending",
      });
      setIsRefreshing(true);

      const trackedRequest = () => {
        const currentGeneration = generationRef.current;
        const tracked = currentGeneration.requests.get(requestSlot);
        if (
          currentGeneration.key !== generationKey ||
          tracked?.scopeKey !== requestScopeKey ||
          tracked.token !== token
        ) {
          return null;
        }
        return { generation: currentGeneration, tracked };
      };

      return request.then(
        (value) => {
          const current = trackedRequest();
          if (!current) return value;

          current.tracked.status = "succeeded";
          finishGeneration(current.generation, setIsRefreshing, () =>
            setLastUpdated({
              scopeKey: timestampScopeKey,
              value: Date.now(),
            }),
          );
          return value;
        },
        (error: unknown) => {
          const current = trackedRequest();
          if (current) {
            if (isAbortError(error)) {
              current.generation.requests.delete(requestSlot);
              finishGeneration(current.generation, setIsRefreshing, () =>
                setLastUpdated({
                  scopeKey: timestampScopeKey,
                  value: Date.now(),
                }),
              );
            } else {
              current.tracked.status = "failed";
              finishGeneration(
                current.generation,
                setIsRefreshing,
                () => undefined,
              );
            }
          }
          throw error;
        },
      );
    },
    [generationKey, timestampScopeKey],
  );

  return {
    isRefreshing,
    lastUpdatedAt:
      lastUpdated?.scopeKey === timestampScopeKey ? lastUpdated.value : null,
    trackActivityRequest,
  };
}

function finishGeneration(
  generation: RefreshGeneration,
  setIsRefreshing: (value: boolean) => void,
  markUpdated: () => void,
): void {
  if (hasPendingRequests(generation)) return;

  setIsRefreshing(false);
  const requests = Array.from(generation.requests.values());
  if (
    requests.length > 0 &&
    requests.every((request) => request.status === "succeeded")
  ) {
    markUpdated();
  }
}

function hasPendingRequests(generation: RefreshGeneration): boolean {
  return Array.from(generation.requests.values()).some(
    (request) => request.status === "pending",
  );
}

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}
