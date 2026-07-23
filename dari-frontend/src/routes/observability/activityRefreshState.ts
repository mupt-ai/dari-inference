import { useCallback, useLayoutEffect, useRef, useState } from "react";

export type TrackActivityRequest = <T>(
  requestSlot: string,
  requestScopeKey: string,
  request: Promise<T>,
  options?: { optional?: boolean },
) => Promise<T>;

type TrackedRequest = {
  scopeKey: string;
  token: symbol;
  status: "pending" | "succeeded" | "failed";
  required: boolean;
};

type RefreshGeneration = {
  requests: Map<string, TrackedRequest>;
  completed: boolean;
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
    requests: new Map(),
    completed: false,
  });
  const timestampScopeKeyRef = useRef(timestampScopeKey);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [lastUpdated, setLastUpdated] = useState<{
    scopeKey: string;
    value: number;
  } | null>(null);

  useLayoutEffect(() => {
    const generation: RefreshGeneration = {
      requests: new Map(),
      completed: false,
    };
    generationRef.current = generation;
    timestampScopeKeyRef.current = timestampScopeKey;
    setIsRefreshing(false);
  }, [generationKey, timestampScopeKey]);

  const trackActivityRequest = useCallback<TrackActivityRequest>(
    (requestSlot, requestScopeKey, request, options) => {
      const token = Symbol(requestSlot);
      const generation = generationRef.current;
      // Pagination, sorting, and search reuse the current generation. Once its
      // dashboard requests settle, those local requests must not reopen it.
      if (
        generation.completed ||
        (options?.optional && generation.requests.size === 0)
      ) {
        return request;
      }
      generation.requests.set(requestSlot, {
        scopeKey: requestScopeKey,
        token,
        status: "pending",
        required: !options?.optional,
      });
      setIsRefreshing(true);
      const markUpdated = () =>
        setLastUpdated({
          scopeKey: timestampScopeKeyRef.current,
          value: Date.now(),
        });

      const trackedRequest = () => {
        const currentGeneration = generationRef.current;
        const tracked = currentGeneration.requests.get(requestSlot);
        if (
          currentGeneration !== generation ||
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
          finishGeneration(current.generation, setIsRefreshing, markUpdated);
          return value;
        },
        (error: unknown) => {
          const current = trackedRequest();
          if (current) {
            if (isAbortError(error)) {
              current.generation.requests.delete(requestSlot);
              finishGeneration(
                current.generation,
                setIsRefreshing,
                markUpdated,
              );
            } else {
              current.tracked.status = "failed";
              finishGeneration(
                current.generation,
                setIsRefreshing,
                markUpdated,
              );
            }
          }
          throw error;
        },
      );
    },
    [],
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

  generation.completed = true;
  setIsRefreshing(false);
  const requests = Array.from(generation.requests.values());
  const requiredRequests = requests.filter((request) => request.required);
  if (
    requiredRequests.length > 0 &&
    requiredRequests.every((request) => request.status === "succeeded")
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
