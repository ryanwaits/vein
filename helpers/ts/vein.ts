/**
 * Zero-dependency Vein test helper for Bun, Node.js, Vitest, and Jest.
 *
 * Spawns an ephemeral Vein instance on an OS-assigned port, lets you run
 * migrations once on `main`, and forks isolated writable CoW branches in ~4 ms
 * per test file or worker.
 *
 * Example:
 *   const vein = await startVein();
 *   await runMigrations(vein.url);
 *   await vein.withBranch(async (dbUrl) => {
 *     // isolated database cloned from `main`; auto-dropped when callback ends
 *   });
 *   await vein.stop();
 */

import { spawn, type ChildProcess } from "node:child_process";
import { randomBytes } from "node:crypto";
import net from "node:net";

/**
 * Returns `true` when tests are running against Vein (`VEIN=1` set by
 * `startVein()` or your test runner). Use this to skip PostgreSQL-internal
 * `EXPLAIN` planner-text tests in local/PR Vein runs while keeping them active
 * on your production-matching Postgres CI gate:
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

export interface VeinHandle {
  host: string;
  port: number;
  url: string;
  /** Fork a writable CoW branch from `template` (default `"main"`). */
  fork: (name?: string, template?: string) => Promise<VeinBranch>;
  /** Fork a branch, run `fn(branchUrl)`, and always drop it afterward. */
  withBranch: <T>(fn: (branchUrl: string, branchName: string) => Promise<T>, template?: string) => Promise<T>;
  /** Cleanly terminate the Vein server process. */
  stop: () => Promise<void>;
}

/** Minimal PG Wire v3 Simple Query over raw TCP (zero npm dependencies). */
function pgSimpleQuery(host: string, port: number, database: string, sql: string): Promise<void> {
  return new Promise((resolve, reject) => {
    const sock = net.createConnection({ host, port });
    let buf = Buffer.alloc(0);
    let sentQuery = false;
    let errMsg: string | null = null;

    const cleanup = () => {
      sock.removeAllListeners();
      sock.destroy();
    };

    sock.on("error", (err) => {
      cleanup();
      reject(err);
    });

    sock.on("connect", () => {
      // StartupMessage: length(4) + protocol 3.0(4) + user\0postgres\0database\0<db>\0\0
      const payload = Buffer.from(`user\0postgres\0database\0${database}\0\0`, "utf8");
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
            // Send Terminate ('X') and close
            const term = Buffer.from([0x58, 0, 0, 0, 4]);
            sock.end(term);
            cleanup();
            if (errMsg) reject(new Error(errMsg));
            else resolve();
            return;
          }
        }
      }
    });
  });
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

  const fork = async (name?: string, template = "main"): Promise<VeinBranch> => {
    const branchName = name ?? `vein_t_${randomBytes(6).toString("hex")}`;
    await pgSimpleQuery(host, boundPort, "main", `CREATE DATABASE "${branchName}" TEMPLATE "${template}"`);
    const branchUrl = `postgresql://postgres@${host}:${boundPort}/${branchName}`;
    return {
      name: branchName,
      url: branchUrl,
      drop: async () => {
        await pgSimpleQuery(host, boundPort, "main", `DROP DATABASE IF EXISTS "${branchName}" WITH (FORCE)`);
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

  return { host, port: boundPort, url: readyUrl, fork, withBranch, stop };
}
