// Type-only, with `Bun.SQL` at call time: Node consumers of the hosted
// platform (dari-training) load this module without the `bun` package.
import type { SQL } from "bun";
import { HttpError } from "@mupt-ai/dari-gateway/http/errors";

type Env = Record<string, string | undefined>;

const DEFAULT_POOL_SIZE = 3;
// Matches the control plane's 1s checkout timeout: a request waiting longer
// for a connection is told to retry rather than queueing behind the
// routing runtime's own deadline.
const POOL_ACQUIRE_TIMEOUT_MS = 1_000;

export type RoutingDb = {
  /** Runs `use` on one pooled connection, or fails fast with a 503 when none frees up. */
  run<T>(use: (sql: SQL) => Promise<T>): Promise<T>;
  close(): Promise<void>;
};

/**
 * The routing service's own read-write connection to the control plane's
 * Postgres (`DARI_ROUTING_DATABASE_URL`, the `routing_service_writer` role).
 * Short statement and lock timeouts keep a slow query from holding a
 * connection inference needs.
 */
export function routingDb(env: Env = process.env): RoutingDb {
  const url = env.DARI_ROUTING_DATABASE_URL?.trim();
  if (!url) throw new Error("DARI_ROUTING_DATABASE_URL is not configured.");
  const sql = new Bun.SQL({
    url,
    max: Number(env.DARI_ROUTING_DATABASE_POOL_SIZE ?? DEFAULT_POOL_SIZE),
    idleTimeout: 60,
    prepare: false,
    connection: {
      statement_timeout: "3000",
      lock_timeout: "1000",
      idle_in_transaction_session_timeout: "20000",
      application_name: "dari-routing",
    },
  });
  return {
    async run(use) {
      // Bun 1.3.14 waits for a connection however long it takes (reserve's
      // `signal` is not honoured), so the wait is raced here; a connection
      // that arrives after the caller gave up goes straight back.
      const pending = sql.reserve();
      let timer: ReturnType<typeof setTimeout> | undefined;
      const timedOut = new Promise<null>((resolve) => {
        timer = setTimeout(() => resolve(null), POOL_ACQUIRE_TIMEOUT_MS);
      });
      const reserved = await Promise.race([pending, timedOut]).finally(() => clearTimeout(timer));
      if (reserved === null) {
        pending.then((late) => late.release(), () => undefined);
        throw poolExhausted();
      }
      try {
        return await use(reserved);
      } finally {
        reserved.release();
      }
    },
    close: () => sql.close(),
  };
}

let shared: RoutingDb | undefined;

/** The process's one pool, opened on first use so an unconfigured URL fails the request that needs it. */
export function sharedRoutingDb(): RoutingDb {
  shared ??= routingDb();
  return shared;
}

function poolExhausted(): HttpError {
  return new HttpError(503, "Dari is busy. Retry shortly.", "database_pool_exhausted", undefined, {
    "Retry-After": "1",
  });
}

/**
 * Selects a timestamptz as the text Python's `isoformat()` writes: UTC with
 * `+00:00`, and microseconds only when they are not zero. Bun decodes timestamps to `Date`, which drops microseconds, and
 * the router and control plane compare these values as ISO strings, so a
 * round trip through `Date` would make an equal timestamp compare unequal.
 *
 * `column` is interpolated as SQL: pass only a literal column name.
 */
export function isoTimestamp(column: string): string {
  if (!/^[a-z_][a-z0-9_.]*$/i.test(column)) throw new Error(`Not a column name: ${column}`);
  return `replace(to_char(${column} AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"+00:00"'), '.000000+', '+')`;
}
