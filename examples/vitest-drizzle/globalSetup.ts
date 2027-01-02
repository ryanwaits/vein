import { startVein } from "../../helpers/ts/vein";
import pg from "pg";

/**
 * Vitest globalSetup: starts ONE ephemeral Vein server, runs schema migrations
 * once on `main`, and shares `VEIN_URL` with all parallel test workers.
 *
 * Each test file then calls `connectVein().withBranch(...)` to fork an
 * isolated CoW copy of `main` in <1 ms — zero Docker, zero table truncation.
 */
export default async function setup() {
  const vein = await startVein({ memory: true });
  process.env.VEIN_URL = vein.url;
  process.env.VEIN = "1";

  // Run your Drizzle / Prisma / raw SQL migrations ONCE on `main`:
  const pool = new pg.Pool({ connectionString: vein.url });
  try {
    await pool.query(`
      CREATE TYPE user_role AS ENUM ('admin', 'member', 'guest');
      CREATE TABLE users (
        id SERIAL PRIMARY KEY,
        email TEXT NOT NULL UNIQUE,
        role user_role NOT NULL DEFAULT 'member'
      );
      INSERT INTO users (email, role) VALUES ('seed@example.com', 'admin');
    `);
  } finally {
    await pool.end();
  }

  return async () => {
    await vein.stop();
  };
}
