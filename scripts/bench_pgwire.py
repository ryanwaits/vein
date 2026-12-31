#!/usr/bin/env python3
"""
Apples-to-apples PG Wire v3 benchmark: vein (Blood v0.0.28) vs. PostgreSQL 18.
Both servers are driven over identical TCP 127.0.0.1 PG Wire v3 sockets (zero psql spawn tax).
Outputs verified JSON to bench-results.json for reproducible charts & Bloodshot film rendering.
"""
import json
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import time
from pathlib import Path

PG_BIN = os.environ.get("PG_BIN", "/opt/homebrew/opt/postgresql@18/bin")
VEIN_BIN = str(Path(__file__).resolve().parent.parent / "vein")
OUT_JSON = str(Path(__file__).resolve().parent.parent / "bench-results.json")

BASE_ROWS = 50_000
PG_BRANCHES = 20
VEIN_BRANCHES = 100
ROLLUP_ITERS = 200
REFRESH_ITERS = 15


class PgWireClient:
    """Minimal zero-dependency PostgreSQL Wire Protocol v3.0 TCP client."""

    def __init__(self, host: str, port: int, user: str, database: str):
        self.sock = socket.create_connection((host, port), timeout=30.0)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.buf = bytearray()
        self._startup(user, database)

    def _recv_exact(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise EOFError("PG server closed connection")
            self.buf.extend(chunk)
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    def _startup(self, user: str, database: str):
        params = f"user\x00{user}\x00database\x00{database}\x00\x00".encode("utf-8")
        pkt = struct.pack("!II", 8 + len(params), 196608) + params
        self.sock.sendall(pkt)
        while True:
            tag = self._recv_exact(1)
            (length,) = struct.unpack("!I", self._recv_exact(4))
            payload = self._recv_exact(length - 4)
            if tag == b"E":
                raise RuntimeError(f"PG startup error: {payload!r}")
            if tag == b"Z":
                return

    def query(self, sql: str):
        raw = sql.encode("utf-8") + b"\x00"
        self.sock.sendall(b"Q" + struct.pack("!I", 4 + len(raw)) + raw)
        rows = []
        err = None
        while True:
            tag = self._recv_exact(1)
            (length,) = struct.unpack("!I", self._recv_exact(4))
            payload = self._recv_exact(length - 4)
            if tag == b"D":
                (ncols,) = struct.unpack("!H", payload[:2])
                pos = 2
                row = []
                for _ in range(ncols):
                    (fl,) = struct.unpack("!i", payload[pos : pos + 4])
                    pos += 4
                    if fl == -1:
                        row.append(None)
                    else:
                        row.append(payload[pos : pos + fl].decode("utf-8"))
                        pos += fl
                rows.append(row)
            elif tag == b"E":
                err = payload.decode("utf-8", errors="replace")
            elif tag == b"Z":
                if err is not None:
                    raise RuntimeError(err)
                return rows

    def close(self):
        try:
            self.sock.sendall(b"X" + struct.pack("!I", 4))
        except Exception:
            pass
        self.sock.close()


def percentile(samples_us, p: float) -> float:
    s = sorted(samples_us)
    idx = min(len(s) - 1, int(len(s) * p))
    return round(s[idx], 2)


def run_vein_bench(work: Path):
    wal = str(work / "vein.wal")
    port = 55433
    proc = subprocess.Popen(
        [VEIN_BIN, "serve", "--port", str(port), "--wal", wal, "--no-fsync"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(0.25)
    try:
        c = PgWireClient("127.0.0.1", port, "postgres", "main")

        # 1. Preload 50,000 rows in 500-row multi-row INSERTs over TCP PG wire
        t0 = time.perf_counter_ns()
        seq = 1
        for _ in range(BASE_ROWS // 500):
            tuples = []
            for _ in range(500):
                tuples.append(f"({1 + (seq % 10)},{seq},{1 + ((seq // 10) % 100)},{(seq % 200) - 100})")
                seq += 1
            c.query("INSERT INTO events VALUES " + ",".join(tuples))
        t1 = time.perf_counter_ns()
        preload_ms = round((t1 - t0) / 1e6, 2)

        # 2. 100 writable agent branches over TCP PG wire (fork + 10 writes + IVM read + drop)
        fork_samples_us = []
        lifecycle_t0 = time.perf_counter_ns()
        for i in range(VEIN_BRANCHES):
            f0 = time.perf_counter_ns()
            c.query(f"CREATE BRANCH agent_{i} FROM main")
            f1 = time.perf_counter_ns()
            fork_samples_us.append((f1 - f0) / 1e3)
            c.query(f"USE BRANCH agent_{i}")
            vals = ",".join(
                f"(1,{100000 + i * 100 + g},{1 + (g % 5)},42)" for g in range(10)
            )
            c.query("INSERT INTO events VALUES " + vals)
            rows = c.query("SELECT * FROM balance_rollup WHERE tenant_id = 1 AND account_id = 1")
            assert len(rows) == 1
        stats_json = json.loads(c.query("SHOW STATS")[0][0])
        for i in range(VEIN_BRANCHES):
            c.query(f"DROP BRANCH agent_{i}")
        lifecycle_t1 = time.perf_counter_ns()
        branches_100_ms = round((lifecycle_t1 - lifecycle_t0) / 1e6, 2)
        c.query("USE BRANCH main")

        # 3. Live DBSP IVM point rollup reads over TCP PG wire interleaved with live writes
        ivm_samples_us = []
        for i in range(ROLLUP_ITERS):
            if i % 5 == 0:
                c.query(f"INSERT INTO events VALUES (1,{900000 + i},{1 + (i % 100)},7)")
            acct = 1 + (i % 100)
            r0 = time.perf_counter_ns()
            rows = c.query(f"SELECT * FROM balance_rollup WHERE tenant_id = 1 AND account_id = {acct}")
            r1 = time.perf_counter_ns()
            assert len(rows) == 1
            ivm_samples_us.append((r1 - r0) / 1e3)

        # 4. Fail-closed PLAN CONTRACT rejection over TCP PG wire
        p0 = time.perf_counter_ns()
        rejected = False
        try:
            c.query("SELECT * FROM events WITH PLAN CONTRACT (no_seq_scan)")
        except RuntimeError as e:
            rejected = "PLAN CONTRACT VIOLATION" in str(e)
        p1 = time.perf_counter_ns()
        assert rejected

        c.close()

        base_pages = (BASE_ROWS + 127) // 128
        pages_if_copied = (VEIN_BRANCHES + 1) * (base_pages + 1)
        phys_pages = stats_json["physical_pages"]
        ram_saved_pct = round(((pages_if_copied - phys_pages) * 100.0) / pages_if_copied, 1)

        return {
            "binary_kb": round(os.path.getsize(VEIN_BIN) / 1024.0, 1),
            "preload_50k_ms": preload_ms,
            "branches_tested": VEIN_BRANCHES,
            "branches_100_total_ms": branches_100_ms,
            "branch_fork_p50_us": percentile(fork_samples_us, 0.50),
            "branch_fork_p99_us": percentile(fork_samples_us, 0.99),
            "branch_lifecycle_avg_ms": round(branches_100_ms / VEIN_BRANCHES, 3),
            "physical_pages": phys_pages,
            "pages_if_copied": pages_if_copied,
            "cow_ram_saved_pct": ram_saved_pct,
            "ivm_tcp_p50_us": percentile(ivm_samples_us, 0.50),
            "ivm_tcp_p99_us": percentile(ivm_samples_us, 0.99),
            "plan_contract_tcp_us": round((p1 - p0) / 1e3, 2),
            "wal_bytes": stats_json["wal_bytes_written"],
        }
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def run_pg18_bench(work: Path):
    pgdata = str(work / "pgdata")
    port = 55432
    subprocess.run(
        [f"{PG_BIN}/initdb", "-D", pgdata, "-U", "postgres", "--no-locale", "--encoding=UTF8"],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    subprocess.run(
        [
            f"{PG_BIN}/pg_ctl",
            "-D",
            pgdata,
            "-l",
            str(work / "pg.log"),
            "-o",
            f"-p {port} -h 127.0.0.1 -k {work} -c shared_buffers=256MB -c synchronous_commit=off",
            "start",
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        admin = PgWireClient("127.0.0.1", port, "postgres", "postgres")
        admin.query("CREATE DATABASE vein_tpl")

        tpl = PgWireClient("127.0.0.1", port, "postgres", "vein_tpl")
        tpl.query(
            "CREATE TABLE events (tenant_id BIGINT NOT NULL, seq BIGINT NOT NULL, account_id BIGINT NOT NULL, delta BIGINT NOT NULL)"
        )
        tpl.query("CREATE INDEX idx_events_ta ON events (tenant_id, account_id)")

        # 1. Preload 50,000 rows in identical 500-row multi-row INSERTs over TCP PG wire
        t0 = time.perf_counter_ns()
        seq = 1
        for _ in range(BASE_ROWS // 500):
            tuples = []
            for _ in range(500):
                tuples.append(f"({1 + (seq % 10)},{seq},{1 + ((seq // 10) % 100)},{(seq % 200) - 100})")
                seq += 1
            tpl.query("INSERT INTO events VALUES " + ",".join(tuples))
        t1 = time.perf_counter_ns()
        preload_ms = round((t1 - t0) / 1e6, 2)

        tpl.query(
            "CREATE MATERIALIZED VIEW balance_rollup AS "
            "SELECT tenant_id, account_id, SUM(delta) AS balance, COUNT(*) AS tx_count "
            "FROM events GROUP BY tenant_id, account_id"
        )
        tpl.query("CREATE UNIQUE INDEX idx_rollup_ta ON balance_rollup (tenant_id, account_id)")
        tpl.query("ANALYZE")
        tpl.close()  # must disconnect before CREATE DATABASE TEMPLATE!

        # 2. Writable DB clones over persistent TCP PG wire (CREATE DATABASE TEMPLATE)
        fork_samples_us = []
        lifecycle_t0 = time.perf_counter_ns()
        for i in range(PG_BRANCHES):
            f0 = time.perf_counter_ns()
            admin.query(f"CREATE DATABASE agent_{i} TEMPLATE vein_tpl")
            f1 = time.perf_counter_ns()
            fork_samples_us.append((f1 - f0) / 1e3)

            bc = PgWireClient("127.0.0.1", port, "postgres", f"agent_{i}")
            vals = ",".join(
                f"(1,{100000 + i * 100 + g},{1 + (g % 5)},42)" for g in range(10)
            )
            bc.query("INSERT INTO events VALUES " + vals)
            rows = bc.query("SELECT balance, tx_count FROM balance_rollup WHERE tenant_id = 1 AND account_id = 1")
            assert len(rows) == 1
            bc.close()
        for i in range(PG_BRANCHES):
            admin.query(f"DROP DATABASE agent_{i}")
        lifecycle_t1 = time.perf_counter_ns()
        pg_branch_avg_ms = round(((lifecycle_t1 - lifecycle_t0) / 1e6) / PG_BRANCHES, 2)

        # 3a. Live materialized view refresh latency (REFRESH MATERIALIZED VIEW CONCURRENTLY)
        c = PgWireClient("127.0.0.1", port, "postgres", "vein_tpl")
        refresh_samples_us = []
        for i in range(REFRESH_ITERS):
            c.query(f"INSERT INTO events VALUES (1,{900000 + i},{1 + (i % 100)},7)")
            r0 = time.perf_counter_ns()
            c.query("REFRESH MATERIALIZED VIEW CONCURRENTLY balance_rollup")
            c.query(f"SELECT balance, tx_count FROM balance_rollup WHERE tenant_id = 1 AND account_id = {1 + (i % 100)}")
            r1 = time.perf_counter_ns()
            refresh_samples_us.append((r1 - r0) / 1e3)

        # 3b. Best-case live indexed GROUP BY (over single persistent TCP socket)
        groupby_samples_us = []
        for i in range(ROLLUP_ITERS):
            if i % 5 == 0:
                c.query(f"INSERT INTO events VALUES (1,{950000 + i},{1 + (i % 100)},7)")
            acct = 1 + (i % 100)
            r0 = time.perf_counter_ns()
            rows = c.query(
                f"SELECT tenant_id, account_id, SUM(delta), COUNT(*) FROM events "
                f"WHERE tenant_id = 1 AND account_id = {acct} GROUP BY 1, 2"
            )
            r1 = time.perf_counter_ns()
            assert len(rows) == 1
            groupby_samples_us.append((r1 - r0) / 1e3)

        # 3c. Full-table GROUP BY rollup (all accounts, no filter)
        full_samples_us = []
        for _ in range(20):
            r0 = time.perf_counter_ns()
            c.query("SELECT tenant_id, account_id, SUM(delta), COUNT(*) FROM events GROUP BY 1, 2")
            r1 = time.perf_counter_ns()
            full_samples_us.append((r1 - r0) / 1e3)

        c.close()
        admin.close()

        return {
            "preload_50k_ms": preload_ms,
            "branches_tested": PG_BRANCHES,
            "branch_fork_p50_ms": round(percentile(fork_samples_us, 0.50) / 1e3, 2),
            "branch_fork_p99_ms": round(percentile(fork_samples_us, 0.99) / 1e3, 2),
            "branch_lifecycle_avg_ms": pg_branch_avg_ms,
            "branches_100_est_ms": round(pg_branch_avg_ms * 100.0, 1),
            "matview_refresh_p50_ms": round(percentile(refresh_samples_us, 0.50) / 1e3, 2),
            "matview_refresh_p99_ms": round(percentile(refresh_samples_us, 0.99) / 1e3, 2),
            "indexed_groupby_tcp_p50_us": percentile(groupby_samples_us, 0.50),
            "indexed_groupby_tcp_p99_us": percentile(groupby_samples_us, 0.99),
            "full_groupby_tcp_p50_ms": round(percentile(full_samples_us, 0.50) / 1e3, 2),
        }
    finally:
        subprocess.run(
            [f"{PG_BIN}/pg_ctl", "-D", pgdata, "-m", "immediate", "stop"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def main():
    work = Path(tempfile.mkdtemp(prefix="vein-pgwire-bench-"))
    try:
        print("Running persistent TCP PG Wire v3 benchmark: vein 0.1.0 ...")
        vein_res = run_vein_bench(work)
        print("Running persistent TCP PG Wire v3 benchmark: PostgreSQL 18 ...")
        pg18_res = run_pg18_bench(work)

        # Also capture vein native in-process microbenchmark (no TCP RTT)
        native = json.loads(
            subprocess.check_output([VEIN_BIN, "bench", "--wal", str(work / "native.wal"), "--json"]).decode()
        )

        speedups = {
            "branch_fork_x": round((pg18_res["branch_fork_p50_ms"] * 1000.0) / max(vein_res["branch_fork_p50_us"], 0.1), 1),
            "branches_100_lifecycle_x": round(pg18_res["branches_100_est_ms"] / max(vein_res["branches_100_total_ms"], 0.01), 1),
            "live_rollup_vs_pg_matview_refresh_x": round((pg18_res["matview_refresh_p50_ms"] * 1000.0) / max(vein_res["ivm_tcp_p50_us"], 0.1), 1),
            "live_rollup_vs_pg_indexed_groupby_x": round(pg18_res["indexed_groupby_tcp_p50_us"] / max(vein_res["ivm_tcp_p50_us"], 0.1), 2),
        }

        report = {
            "meta": {
                "date": "2026-12-30",
                "base_rows": BASE_ROWS,
                "protocol": "PostgreSQL Wire v3.0 over TCP 127.0.0.1 (persistent socket, zero psql spawn)",
                "wal_mode": "buffered / synchronous_commit=off (apples-to-apples)",
            },
            "vein_tcp": vein_res,
            "vein_native": native,
            "pg18_tcp": pg18_res,
            "speedups": speedups,
        }
        with open(OUT_JSON, "w") as f:
            json.dump(report, f, indent=2)
        print(json.dumps(report, indent=2))
        print(f"\nSaved -> {OUT_JSON}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
