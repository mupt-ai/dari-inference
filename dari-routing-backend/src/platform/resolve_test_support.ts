import type { ComposeResolve } from "./hosted_platform";

/** Where tests answer resolve with a fetch mock. */
export const TEST_RESOLVE_ORIGIN = "https://resolve.test";

/**
 * Resolve answered by `fetch` at TEST_RESOLVE_ORIGIN, so a test scripts what
 * each router resolves to without a database.
 */
export const resolveOverFetch: ComposeResolve = async (routerId, body) => {
  const response = await fetch(`${TEST_RESOLVE_ORIGIN}/routers/${encodeURIComponent(routerId)}/resolve`, {
    method: "POST",
    body: JSON.stringify(body),
  });
  let payload: unknown = null;
  try {
    payload = await response.json();
  } catch {
    // A body that is not JSON fails resolve's shape check.
  }
  return { status: response.status, body: payload };
};
