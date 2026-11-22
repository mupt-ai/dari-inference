import { SQL } from "bun";
import { describe } from "bun:test";
import { newId } from "./ids";

/**
 * Postgres-backed tests run against `DARI_ROUTING_TEST_DATABASE_URL`, a
 * database migrated to head (`uv run alembic -c libs/db/alembic.ini upgrade
 * head` in dari-backend). Their queries run as `routing_service_writer`, so a
 * grant the service lacks fails the test; seeding uses the URL's own user.
 */
export const TEST_DATABASE_URL = process.env.DARI_ROUTING_TEST_DATABASE_URL?.trim() || null;

/** `describe` that skips, saying why, when no test database is configured. */
export function describeWithDatabase(name: string, body: () => void): void {
  if (TEST_DATABASE_URL) {
    describe(name, body);
    return;
  }
  console.warn(`Skipping "${name}": DARI_ROUTING_TEST_DATABASE_URL is not set.`);
  describe.skip(name, body);
}

/** Seeding and cleanup, as the database owner. */
export function adminSql(): SQL {
  return new SQL({ url: TEST_DATABASE_URL!, max: 2, prepare: false });
}

/** The service's own privileges: every connection runs `SET ROLE routing_service_writer`. */
export async function writerSql(): Promise<SQL> {
  await ensureWriterRoleForTests();
  return new SQL({ url: TEST_DATABASE_URL!, max: 2, prepare: false, connection: { role: WRITER_ROLE } });
}

/** A fresh user and an organization they own, as the owner; returns their IDs. */
export async function seedOrganization(admin: SQL): Promise<{ organizationId: string; userId: string }> {
  const userId = newId("usr");
  const organizationId = newId("org");
  await admin`INSERT INTO users (id, supabase_user_id, email) VALUES (${userId}, ${userId}, ${`${userId}@example.test`})`;
  await admin`
    INSERT INTO organizations (id, name, slug, created_by_user_id)
    VALUES (${organizationId}, 'Test Org', ${organizationId}, ${userId})
  `;
  await admin`
    INSERT INTO organization_memberships (organization_id, user_id, role)
    VALUES (${organizationId}, ${userId}, 'OWNER')
  `;
  return { organizationId, userId };
}

const WRITER_ROLE ="routing_service_writer";

// TEST-ONLY. The migration that creates routing_service_writer lands in a
// sibling PR; until it is in this database, create the role here with the
// grants these modules need. Once the migration exists it wins: nothing is
// granted to a role that is already there.
async function ensureWriterRoleForTests(): Promise<void> {
  const admin = adminSql();
  try {
    const [existing] = await admin`SELECT 1 AS present FROM pg_roles WHERE rolname = ${WRITER_ROLE}`;
    if (existing) return;
    await admin.unsafe(`
      CREATE ROLE ${WRITER_ROLE} NOLOGIN;
      GRANT USAGE ON SCHEMA public TO ${WRITER_ROLE};
      GRANT SELECT ON organization_api_keys, organizations, users, organization_credit_grants,
        cost_events, organization_billing_subscriptions TO ${WRITER_ROLE};
      GRANT UPDATE (last_used_at) ON organization_api_keys TO ${WRITER_ROLE};
    `);
  } finally {
    await admin.close();
  }
}
