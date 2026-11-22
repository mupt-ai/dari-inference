import { expect, test } from "bun:test";

import { HttpError } from "@mupt-ai/dari-gateway/http/errors";
import { isoTimestamp, routingDb } from "./client";
import { describeWithDatabase, TEST_DATABASE_URL } from "./test_support";

test("needs its database", () => {
  expect(() => routingDb({})).toThrow("DARI_ROUTING_DATABASE_URL is not configured.");
});

test("timestamps are formatted only from column names", () => {
  expect(() => isoTimestamp("created_at; DROP TABLE users")).toThrow("Not a column name");
});

describeWithDatabase("routing database", () => {
  test("connections carry the service's timeouts and name", async () => {
    const db = routingDb({ DARI_ROUTING_DATABASE_URL: TEST_DATABASE_URL! });
    try {
      const [row] = await db.run(
        (sql) => sql`
          SELECT current_setting('statement_timeout') AS statement,
                 current_setting('lock_timeout') AS lock,
                 current_setting('idle_in_transaction_session_timeout') AS idle,
                 current_setting('application_name') AS name
        `,
      );
      expect(row).toEqual({ statement: "3s", lock: "1s", idle: "20s", name: "dari-routing" });
    } finally {
      await db.close();
    }
  });

  test("timestamps read back with Python's microseconds and offset", async () => {
    const db = routingDb({ DARI_ROUTING_DATABASE_URL: TEST_DATABASE_URL! });
    try {
      const [row] = await db.run(
        (sql) => sql`
          SELECT ${sql.unsafe(isoTimestamp("t"))} AS iso, ${sql.unsafe(isoTimestamp("w"))} AS whole
          FROM (SELECT '2026-03-04 05:06:07.123456-08'::timestamptz AS t,
                       '2026-03-04 05:06:07-08'::timestamptz AS w) AS v
        `,
      );
      // Python's isoformat() omits the fraction when microseconds are zero.
      expect(row).toEqual({ iso: "2026-03-04T13:06:07.123456+00:00", whole: "2026-03-04T13:06:07+00:00" });
    } finally {
      await db.close();
    }
  });

  test("a request that finds no free connection is told to retry", async () => {
    const db = routingDb({ DARI_ROUTING_DATABASE_URL: TEST_DATABASE_URL!, DARI_ROUTING_DATABASE_POOL_SIZE: "1" });
    try {
      const holding = db.run((sql) => sql`SELECT pg_sleep(1.5)`);
      await Bun.sleep(100);
      const refused = await db.run((sql) => sql`SELECT 1`).catch((error: unknown) => error);
      expect(refused).toBeInstanceOf(HttpError);
      expect(refused).toMatchObject({ status: 503, code: "database_pool_exhausted", headers: { "Retry-After": "1" } });
      await holding;
      expect(await db.run((sql) => sql`SELECT 1 AS one`)).toEqual([{ one: 1 }]);
    } finally {
      await db.close();
    }
  });
});
