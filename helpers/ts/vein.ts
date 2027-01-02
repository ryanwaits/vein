/**
 * Zero-dependency Vein test helper for Bun, Node.js, Vitest, Playwright, and Jest.
 *
 * Two usage patterns:
 *   1. Single-process (`startVein`): spawns an ephemeral Vein server on an OS-assigned
 *      port, runs migrations once on `main`, and forks isolated CoW branches in <1 ms.
 *   2. Multi-process / parallel workers (`startVein` in globalSetup + `connectVein` in
 *      workers): start and migrate ONE Vein server in `globalSetup`, pass `VEIN_URL` to
 *      workers, and call `connectVein().withBranch(...)` in every worker file.
 */

import { spawn, type ChildProcess } from "node:child_process";
import { randomBytes } from "node:crypto";
import net from "node:net";

/**
 * Returns `true` when tests are running against Vein (`VEIN=1` set by
 * `startVein()`, `connectVein()`, `vein run`, or your test runner).
 *
 *   describe.skipIf(isVein())("postgres index plan contracts", () => { ... });
 */
export function isVein(): boolean {
  return process.env.VEIN === "1" || process.env.VEIN === "true";
}

export interface StartVeinOptions {
  /** Path to the `vein` binary (defaults to `process.env.VEIN_BIN || "vein"`). */
  binary?: string;
  /** Bind host (defaults to `"127.0.0.1"`). */
  host?: string;
  /** TCP port (defaults to `0` for OS-assigned ephemeral port). */
  port?: number;
  /** Use `--memory` ephemeral CI mode (defaults to `true`). */
  memory?: boolean;
  /** Custom WAL path when `memory: false`. */
  walPath?: string;
  /** Durability mode when `memory: false` (`"sync" | "batch" | "ephemeral"`). */
  durability?: "sync" | "batch" | "ephemeral";
  /** Startup timeout in milliseconds (defaults to `5000`). */
  timeoutMs?: number;
}

export interface VeinBranch {
  name: string;
  url: string;
  drop: () => Promise<void>;
}

export interface VeinBranchInfo {
  id: number;
  name: string;
  parentId: number;
  forkLsn: number;
  rows: number;
  pagesTotal: number;
  pagesShared: number;
  pagesCowDirty: number;
  url: string;
}

export interface VeinHandle {
  host: string;
  port: number;
  url: string;
  /** Fork a writable CoW branch from `template` (default `"main"`). */
  fork: (name?: string, template?: string) => Promise<VeinBranch>;
  /** Fork a branch, run `fn(branchUrl, branchName)`, and always drop it afterward. */
  withBranch: <T>(
    fn: (branchUrl: string, branchName: string) => Promise<T>,
    template?: string,
  ) => Promise<T>;
  /** Drop and re-fork `name` from `template` (default `"main"`) in <1 ms. */
  reset: (name: string, template?: string) => Promise<VeinBranch>;
  /** List live branches and CoW page-sharing stats from `SHOW BRANCHES`. */
  listBranches: () => Promise<VeinBranchInfo[]>;
  /** Cleanly terminate the Vein server process (no-op for `connectVein`). */
  stop: () => Promise<void>;
}

/** Minimal PG Wire v3 Simple Query over raw TCP (zero npm dependencies). */
function pgSimpleQuery(
  host: string,
  port: number,
  user: string,
  database: string,
  sql: string,
): Promise<string[][]> {
  return new Promise((resolve, reject) => {
    const sock = net.createConnection({ host, port });
    let buf = Buffer.alloc(0);
    let sentQuery = false;
    let errMsg: string | null = null;
    const rows: string[][] = [];

    const cleanup = () => {
      sock.removeAllListeners();
      sock.destroy();
    };

    sock.on("error", (err) => {
      cleanup();
      reject(err);
    });

    sock.on("connect", () => {
      const payload = Buffer.from(`user\0${user}\0database\0${database}\0\0`, "utf8");
      const startup = Buffer.alloc(8 + payload.length);
      startup.writeInt32BE(8 + payload.length, 0);
      startup.writeInt32BE(196608, 4);
      payload.copy(startup, 8);
      sock.write(startup);
    });

    sock.on("data", (chunk: Buffer) => {
      buf = Buffer.concat([buf, chunk]);
      while (buf.length >= 5) {
        const type = String.fromCharCode(buf[0]);
        const len = buf.readInt32BE(1);
        if (buf.length < 1 + len) break;
        const body = buf.subarray(5, 1 + len);
        buf = buf.subarray(1 + len);

        if (type === "E") {
          const fields = body.toString("utf8").split("\0");
          const msg = fields.find((f) => f.startsWith("M"))?.slice(1) ?? "vein SQL error";
          errMsg = msg;
        } else if (type === "D") {
          const ncols = body.readUInt16BE(0);
          let off = 2;
          const row: string[] = [];
          for (let c = 0; c < ncols; c++) {
            const flen = body.readInt32BE(off);
            off += 4;
            if (flen < 0) {
              row.push("");
            } else {
              row.push(body.subarray(off, off + flen).toString("utf8"));
              off += flen;
            }
          }
          rows.push(row);
        } else if (type === "Z") {
          if (!sentQuery) {
            sentQuery = true;
            const qBytes = Buffer.from(`${sql}\0`, "utf8");
            const frame = Buffer.alloc(5 + qBytes.length);
            frame[0] = "Q".charCodeAt(0);
            frame.writeInt32BE(4 + qBytes.length, 1);
            qBytes.copy(frame, 5);
            sock.write(frame);
          } else {
            const term = Buffer.from([0x58, 0, 0, 0, 4]);
            sock.end(term);
            cleanup();
            if (errMsg) reject(new Error(errMsg));
            else resolve(rows);
            return;
          }
        }
      }
    });
  });
}

function quoteIdent(name: string): string {
  return `"${name.replace(/"/g, '""')}"`;
}

function buildVeinHandle(
  host: string,
  port: number,
  user: string,
  authPart: string,
  baseUrl: string,
  stop: () => Promise<void>,
): VeinHandle {
  const branchUrlFor = (name: string) => `postgresql://${authPart}@${host}:${port}/${name}`;

  const fork = async (name?: string, template = "main"): Promise<VeinBranch> => {
    const branchName = name ?? `vein_t_${randomBytes(6).toString("hex")}`;
    await pgSimpleQuery(
      host,
      port,
      user,
      "main",
      `CREATE DATABASE ${quoteIdent(branchName)} TEMPLATE ${quoteIdent(template)}`,
    );
    return {
      name: branchName,
      url: branchUrlFor(branchName),
      drop: async () => {
        await pgSimpleQuery(
          host,
          port,
          user,
          "main",
          `DROP DATABASE IF EXISTS ${quoteIdent(branchName)} WITH (FORCE)`,
        );
      },
    };
  };

  const withBranch = async <T>(
    fn: (branchUrl: string, branchName: string) => Promise<T>,
    template = "main",
  ): Promise<T> => {
    const b = await fork(undefined, template);
    try {
      return await fn(b.url, b.name);
    } finally {
      await b.drop().catch(() => {});
    }
  };

  const reset = async (name: string, template = "main"): Promise<VeinBranch> => {
    await pgSimpleQuery(
      host,
      port,
      user,
      "main",
      `DROP DATABASE IF EXISTS ${quoteIdent(name)} WITH (FORCE)`,
    );
    return fork(name, template);
  };

  const listBranches = async (): Promise<VeinBranchInfo[]> => {
    const rows = await pgSimpleQuery(host, port, user, "main", "SHOW BRANCHES");
    return rows.map((r) => ({
      id: Number(r[0]),
      name: r[1],
      parentId: Number(r[2]),
      forkLsn: Number(r[3]),
      rows: Number(r[4]),
      pagesTotal: Number(r[5]),
      pagesShared: Number(r[6]),
      pagesCowDirty: Number(r[7]),
      url: branchUrlFor(r[1]),
    }));
  };

  return { host, port, url: baseUrl, fork, withBranch, reset, listBranches, stop };
}

/**
 * Connect to an already-running Vein server (e.g. started once in Vitest `globalSetup`
 * or `vein serve` in a terminal). Defaults to `VEIN_URL`, `DATABASE_URL`, or
 * `postgresql://postgres@127.0.0.1:5433/main`.
 *
 * Ideal for multi-process parallel test runners: every worker shares one migrated
 * server and forks isolated CoW branches in <1 ms via `vein.withBranch(...)`.
 */
export function connectVein(url?: string): VeinHandle {
  const target =
    url ?? process.env.VEIN_URL ?? process.env.DATABASE_URL ?? "postgresql://postgres@127.0.0.1:5433/main";
  const parsed = new URL(target);
  const host = parsed.hostname || "127.0.0.1";
  const port = parsed.port ? Number(parsed.port) : 5433;
  const user = decodeURIComponent(parsed.username || "postgres");
  const authPart = parsed.password ? `${parsed.username}:${parsed.password}` : parsed.username || "postgres";
  process.env.VEIN = "1";
  return buildVeinHandle(host, port, user, authPart, target, async () => {});
}

export async function startVein(opts: StartVeinOptions = {}): Promise<VeinHandle> {
  const binary = opts.binary ?? process.env.VEIN_BIN ?? "vein";
  const host = opts.host ?? "127.0.0.1";
  const reqPort = opts.port ?? 0;
  const memory = opts.memory ?? true;
  const timeoutMs = opts.timeoutMs ?? 5000;

  const args = ["serve", "--host", host, "--port", String(reqPort), "--quiet"];
  if (memory) {
    args.push("--memory");
  } else {
    if (opts.walPath) args.push("--wal", opts.walPath);
    if (opts.durability) args.push("--durability", opts.durability);
  }

  const child: ChildProcess = spawn(binary, args, { stdio: ["ignore", "pipe", "pipe"] });

  const readyUrl = await new Promise<string>((resolve, reject) => {
    let stdoutBuf = "";
    let stderrBuf = "";
    const timer = setTimeout(() => {
      child.kill("SIGKILL");
      reject(new Error(`Timed out waiting for vein to start (${timeoutMs}ms). stderr: ${stderrBuf}`));
    }, timeoutMs);

    child.stdout?.on("data", (chunk: Buffer) => {
      stdoutBuf += chunk.toString("utf8");
      const m = stdoutBuf.match(/^READY\s+(postgresql:\/\/\S+)/m);
      if (m) {
        clearTimeout(timer);
        resolve(m[1]);
      }
    });

    child.stderr?.on("data", (chunk: Buffer) => {
      stderrBuf += chunk.toString("utf8");
    });

    child.on("error", (err) => {
      clearTimeout(timer);
      reject(err);
    });

    child.on("exit", (code) => {
      clearTimeout(timer);
      reject(new Error(`vein exited prematurely (code=${code}). stderr: ${stderrBuf}`));
    });
  });

  const parsed = new URL(readyUrl);
  const boundPort = Number(parsed.port);
  process.env.VEIN = "1";

  const stop = async (): Promise<void> => {
    if (child.exitCode !== null || child.killed) return;
    await new Promise<void>((resolve) => {
      child.once("exit", () => resolve());
      child.kill("SIGTERM");
      setTimeout(() => {
        if (child.exitCode === null) child.kill("SIGKILL");
        resolve();
      }, 2000).unref();
    });
  };

  return buildVeinHandle(host, boundPort, "postgres", "postgres", readyUrl, stop);
}
