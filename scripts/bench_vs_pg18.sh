#!/usr/bin/env bash
set -euo pipefail

# Head-to-head reproducible benchmark: vein (Blood v0.0.28) vs. local PostgreSQL 18.
# Runs an isolated temp PG 18 cluster (never touches any existing Postgres data dir).

PG_BIN="${PG_BIN:-/opt/homebrew/opt/postgresql@18/bin}"
WORK="$(mktemp -d /tmp/vein-pg18-bench.XXXXXX)"
PGDATA="$WORK/pgdata"
PGPORT=55432
VEIN_WAL="$WORK/vein.wal"
BASE_ROWS=50000
BRANCHES=20 # PG18 CREATE DATABASE TEMPLATE takes ~150-500ms each; 20 gives clean apples-to-apples extrapolation + exact per-branch avg!

cleanup() {
  "$PG_BIN/pg_ctl" -D "$PGDATA" -m immediate stop >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT

echo "=== 1. Running vein bench ==="
./vein bench --wal "$VEIN_WAL" --json > "$WORK/vein.json"
cat "$WORK/vein.json"
echo ""

echo "=== 2. Booting isolated PostgreSQL 18 cluster in $PGDATA ==="
"$PG_BIN/initdb" -D "$PGDATA" -U postgres --no-locale --encoding=UTF8 >/dev/null
"$PG_BIN/pg_ctl" -D "$PGDATA" -l "$WORK/pg.log" -o "-p $PGPORT -k $WORK -c shared_buffers=256MB -c synchronous_commit=off" start >/dev/null

PSQL="$PG_BIN/psql -h $WORK -p $PGPORT -U postgres -v ON_ERROR_STOP=1 -q"

$PSQL -d postgres -c "CREATE DATABASE vein_tpl;"
$PSQL -d vein_tpl <<SQL
CREATE TABLE events (
  tenant_id BIGINT NOT NULL,
  seq       BIGINT NOT NULL,
  account_id BIGINT NOT NULL,
  delta     BIGINT NOT NULL
);
CREATE INDEX idx_events_ta ON events (tenant_id, account_id);

INSERT INTO events
SELECT 1 + (g % 10), g, 1 + (g % 100), (g % 200) - 100
FROM generate_series(1, $BASE_ROWS) AS g;

CREATE MATERIALIZED VIEW balance_rollup AS
SELECT tenant_id, account_id, SUM(delta) AS balance, COUNT(*) AS tx_count
FROM events
GROUP BY tenant_id, account_id;

CREATE UNIQUE INDEX idx_rollup_ta ON balance_rollup (tenant_id, account_id);
ANALYZE;
SQL

echo "=== 3. Benchmarking PG 18: $BRANCHES writable DB clones (CREATE DATABASE TEMPLATE) ==="
T0=$(python3 -c 'import time; print(time.perf_counter_ns())')
for i in $(seq 1 "$BRANCHES"); do
  $PSQL -d postgres -c "CREATE DATABASE agent_$i TEMPLATE vein_tpl;"
  $PSQL -d "agent_$i" -c "INSERT INTO events SELECT 1, 100000 + $i * 100 + g, 1 + (g % 5), 42 FROM generate_series(1, 10) AS g;"
  $PSQL -d "agent_$i" -c "SELECT balance, tx_count FROM balance_rollup WHERE tenant_id = 1 AND account_id = 1;" >/dev/null
done
for i in $(seq 1 "$BRANCHES"); do
  $PSQL -d postgres -c "DROP DATABASE agent_$i;"
done
T1=$(python3 -c 'import time; print(time.perf_counter_ns())')
PG_BRANCH_US=$(( (T1 - T0) / 1000 ))
PG_BRANCH_AVG_US=$(( PG_BRANCH_US / BRANCHES ))

echo "=== 4. Benchmarking PG 18: REFRESH MATERIALIZED VIEW CONCURRENTLY + live GROUP BY ==="
T2=$(python3 -c 'import time; print(time.perf_counter_ns())')
for i in $(seq 1 10); do
  $PSQL -d vein_tpl -c "INSERT INTO events VALUES (1, 900000 + $i, 1, 7);"
  $PSQL -d vein_tpl -c "REFRESH MATERIALIZED VIEW CONCURRENTLY balance_rollup;"
done
T3=$(python3 -c 'import time; print(time.perf_counter_ns())')
PG_REFRESH_AVG_US=$(( (T3 - T2) / 1000 / 10 ))

T4=$(python3 -c 'import time; print(time.perf_counter_ns())')
for i in $(seq 1 20); do
  $PSQL -d vein_tpl -c "SELECT tenant_id, account_id, SUM(delta), COUNT(*) FROM events WHERE tenant_id = 1 AND account_id = 1 GROUP BY 1, 2;" >/dev/null
done
T5=$(python3 -c 'import time; print(time.perf_counter_ns())')
PG_GROUPBY_AVG_US=$(( (T5 - T4) / 1000 / 20 ))

echo ""
echo "=== Summary (Apple Silicon, local PG 18 vs vein 0.1.0) ==="
echo "PG 18: $BRANCHES branches total = ${PG_BRANCH_US} us (avg ${PG_BRANCH_AVG_US} us / branch; 100-branch est = $((PG_BRANCH_AVG_US * 100 / 1000)) ms)"
echo "PG 18: REFRESH MATERIALIZED VIEW CONCURRENTLY avg = ${PG_REFRESH_AVG_US} us"
echo "PG 18: Indexed GROUP BY query avg (via psql)      = ${PG_GROUPBY_AVG_US} us"
