import { describe, it, expect } from "vitest";
import { connectVein } from "../../helpers/ts/vein";
import pg from "pg";

const vein = connectVein(); // Reads process.env.VEIN_URL set by globalSetup

describe("parallel CoW branch isolation", () => {
  it("runs destructive writes in an isolated branch without touching main", async () => {
    await vein.withBranch(async (dbUrl) => {
      const pool = new pg.Pool({ connectionString: dbUrl });
      try {
        await pool.query("INSERT INTO users (email, role) VALUES ('alice@example.com', 'member')");
        const { rows } = await pool.query("SELECT count(*)::int AS n FROM users");
        expect(rows[0].n).toBe(2);
      } finally {
        await pool.end();
      }
    });
  });

  it("sees a clean copy of main in parallel", async () => {
    await vein.withBranch(async (dbUrl) => {
      const pool = new pg.Pool({ connectionString: dbUrl });
      try {
        const { rows } = await pool.query("SELECT email, role FROM users");
        expect(rows).toEqual([{ email: "seed@example.com", role: "admin" }]);
      } finally {
        await pool.end();
      }
    });
  });
});
