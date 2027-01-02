# Zero-Config Parallel Vitest + Vein Example

Start and migrate **one** Vein server in `globalSetup.ts`, then let every Vitest worker call `connectVein().withBranch(...)` to fork an isolated Copy-on-Write database branch in `<1 ms`.

## How It Works

1. **`globalSetup.ts`** calls `startVein({ memory: true })`, exports `process.env.VEIN_URL`, and runs your Drizzle (`drizzle-kit push` / `migrate()`), Prisma (`prisma db push` / `migrate deploy`), or SQL migrations once on `main`.
2. **`example.test.ts`** calls `connectVein()` (zero server startup) and wraps each suite or test in `vein.withBranch(async (dbUrl) => { ... })`.
3. Every branch shares unchanged pages with `main` in RAM, isolates all writes, and is automatically dropped when the callback returns.
