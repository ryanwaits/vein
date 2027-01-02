#!/usr/bin/env python3
"""
Vein vs PostgreSQL 18 Differential Parity Harness.

Runs the exact same SQL workload against both native PostgreSQL 18 and Vein
over PostgreSQL Wire v3 (psycopg v3), asserting 0-diff on returned rows and
SQLSTATE error codes.

Usage:
  uv run --with "psycopg[binary]" python3 scripts/diff_pg18.py
"""

import os
import subprocess
import sys
import time
import psycopg


PG18_PORT = int(os.environ.get("PG18_PORT", "5432"))
PG18_USER = os.environ.get("PG18_USER", os.environ.get("USER", "postgres"))
VEIN_PORT = int(os.environ.get("VEIN_PORT", "5457"))
VEIN_BIN = os.environ.get("VEIN_BIN", "./vein")
TEST_DB = "vein_diff_oracle"


def normalize_val(v):
    if isinstance(v, list):
        return [normalize_val(x) for x in v]
    if isinstance(v, dict):
        return {k: normalize_val(val) for k, val in sorted(v.items())}
    if isinstance(v, float):
        return round(v, 6)
    return v


def normalize_rows(rows):
    return [tuple(normalize_val(c) for c in r) for r in rows]


def run_case(cur_pg, cur_vein, name, sql, expect_error=False, params=None):
    pg_res, pg_err = None, None
    v_res, v_err = None, None

    try:
        cur_pg.execute(sql, params)
        pg_res = normalize_rows(cur_pg.fetchall()) if cur_pg.description else cur_pg.statusmessage.split()[0]
    except psycopg.Error as e:
        pg_err = e.sqlstate
        cur_pg.connection.rollback()

    try:
        cur_vein.execute(sql, params)
        v_res = normalize_rows(cur_vein.fetchall()) if cur_vein.description else cur_vein.statusmessage.split()[0]
    except psycopg.Error as e:
        v_err = e.sqlstate
        cur_vein.connection.rollback()

    if expect_error:
        if pg_err is None or v_err is None or pg_err != v_err:
            raise AssertionError(
                f"[{name}] SQLSTATE mismatch:\n  PG 18: err={pg_err} res={pg_res}\n  Vein : err={v_err} res={v_res}"
            )
        return f"PASS (SQLSTATE {v_err})"

    if pg_err is not None or v_err is not None:
        raise AssertionError(
            f"[{name}] unexpected error:\n  PG 18: err={pg_err} res={pg_res}\n  Vein : err={v_err} res={v_res}"
        )
    if pg_res != v_res:
        raise AssertionError(
            f"[{name}] result diff:\n  PG 18: {pg_res}\n  Vein : {v_res}"
        )
    return "PASS"


def main():
    # 1. Prepare clean database on PG 18
    with psycopg.connect(host="127.0.0.1", port=PG18_PORT, dbname="postgres", user=PG18_USER, autocommit=True) as admin:
        admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
        admin.execute(f"CREATE DATABASE {TEST_DB}")

    # 2. Launch ephemeral Vein server
    srv = subprocess.Popen(
        [VEIN_BIN, "serve", "--memory", "--port", str(VEIN_PORT), "--quiet"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    time.sleep(0.35)

    passed = 0
    failed = 0
    try:
        with (
            psycopg.connect(host="127.0.0.1", port=PG18_PORT, dbname=TEST_DB, user=PG18_USER, autocommit=True) as pg_conn,
            psycopg.connect(host="127.0.0.1", port=VEIN_PORT, dbname="main", user="postgres", autocommit=True) as v_conn,
        ):
            cpg = pg_conn.cursor()
            cv = v_conn.cursor()

            cases = [
                # 1. DDL & Constraints
                ("ddl.create_users", """
                    CREATE TABLE users (
                        id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                        email text NOT NULL UNIQUE,
                        tier text NOT NULL DEFAULT 'free' CHECK (tier IN ('free', 'pro', 'enterprise')),
                        balance numeric(30, 4) NOT NULL DEFAULT 0.0000,
                        tags text[] NOT NULL DEFAULT '{}',
                        meta jsonb NOT NULL DEFAULT '{}'::jsonb
                    )
                """),
                ("ddl.create_orders", """
                    CREATE TABLE orders (
                        id int PRIMARY KEY,
                        user_id int NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        amount numeric(30, 4) NOT NULL CHECK (amount > 0),
                        status text NOT NULL DEFAULT 'open'
                    )
                """),
                ("dml.insert_returning", """
                    INSERT INTO users (email, tier, balance, tags, meta)
                    VALUES
                        ('alice@example.com', 'pro', '10000000000000000000.1234', ARRAY['vip', 'early'], '{"region":"us","score":10}'::jsonb),
                        ('bob@example.com', 'free', '0.1000', ARRAY['trial'], '{"region":"eu","score":5}'::jsonb),
                        ('carol@example.com', 'enterprise', '99999999999999999999.8766', ARRAY['vip'], '{"region":"us","score":20}'::jsonb)
                    RETURNING id, email, tier, balance
                """),

                # 2. Exact Arbitrary-Precision NUMERIC
                ("numeric.decimal_exact", "SELECT '0.1'::numeric + '0.2'::numeric"),
                ("numeric.huge_sum", "SELECT sum(balance) FROM users"),
                ("numeric.order_by", "SELECT email FROM users ORDER BY balance DESC"),

                # 3. JSONB & Arrays
                ("jsonb.operators", """
                    SELECT email, meta->>'region' AS reg
                    FROM users
                    WHERE meta @> '{"region":"us"}'::jsonb AND meta ? 'score'
                    ORDER BY id
                """),
                ("array.any_and_agg", """
                    SELECT array_agg(email ORDER BY id) FROM users WHERE 'vip' = ANY(tags)
                """),
                ("array.remove", """
                    SELECT array_remove(ARRAY['a', 'b', 'a', 'c'], 'a')
                """),
                ("query.join_using", """
                    SELECT a.id, b.id AS bid
                    FROM (SELECT 1 AS id) a
                    JOIN (SELECT 1 AS id) b USING (id)
                """),
                ("catalog.info_schema_char_max_len", """
                    SELECT column_name, character_maximum_length
                    FROM information_schema.columns
                    WHERE table_name = 'users' AND column_name = 'email'
                """),
                ("catalog.pg_sequences", """
                    SELECT count(*) >= 0 FROM pg_catalog.pg_sequences
                """),
                ("func.make_interval_and_to_char", """
                    SELECT to_char(('2026-12-31T12:00:00Z'::timestamptz - make_interval(secs => 60)) AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')
                """),
                ("func.hashtextextended_nonnull", """
                    SELECT hashtextextended('vein', 0) IS NOT NULL
                """),
                ("jsonb.build_object", """
                    SELECT jsonb_build_object('user', email, 'tier', tier) FROM users WHERE id = 1
                """),

                # 4. Upsert & Multi-table DML
                ("dml.upsert_do_update", """
                    INSERT INTO users (email, tier, balance)
                    VALUES ('bob@example.com', 'pro', '50.2500')
                    ON CONFLICT (email) DO UPDATE SET tier = EXCLUDED.tier, balance = users.balance + EXCLUDED.balance
                    RETURNING email, tier, balance
                """),
                ("dml.insert_orders", """
                    INSERT INTO orders VALUES
                        (101, 1, '25.5000', 'paid'),
                        (102, 1, '74.5000', 'paid'),
                        (103, 2, '10.0000', 'open'),
                        (104, 3, '500.0000', 'paid')
                """),
                ("dml.update_from", """
                    UPDATE orders o
                    SET status = 'vip_paid'
                    FROM users u
                    WHERE o.user_id = u.id AND u.tier = 'enterprise'
                    RETURNING o.id, o.status
                """),

                # 5. Joins, Aggregates, HAVING, FILTER, Windows
                ("query.join_group_having", """
                    SELECT u.email, count(o.id) AS cnt, sum(o.amount) AS total
                    FROM users u
                    LEFT JOIN orders o ON o.user_id = u.id
                    GROUP BY u.email
                    HAVING count(o.id) >= 1
                    ORDER BY total DESC
                """),
                ("query.agg_filter", """
                    SELECT count(*) FILTER (WHERE status = 'paid') AS paid_cnt,
                           count(*) FILTER (WHERE status = 'open') AS open_cnt
                    FROM orders
                """),
                ("query.window_row_number", """
                    SELECT id, user_id, row_number() OVER (PARTITION BY user_id ORDER BY amount DESC) AS rn
                    FROM orders
                    ORDER BY id
                """),
                ("query.window_lead_lag", """
                    SELECT id,
                           lag(id) OVER (ORDER BY id) AS prev_id,
                           lead(id) OVER (ORDER BY id) AS next_id,
                           sum(id) OVER () AS total_ids
                    FROM orders
                    ORDER BY id
                """),
                ("query.derived_union_all", """
                    SELECT sum(cnt) AS total_rows
                    FROM (
                        SELECT count(*) AS cnt FROM users
                        UNION ALL
                        SELECT count(*) AS cnt FROM orders
                    ) AS _counts
                """),
                ("query.distinct_on", """
                    SELECT DISTINCT ON (user_id) user_id, id, amount
                    FROM orders
                    ORDER BY user_id, amount DESC
                """),

                # 6. CTEs, Recursive CTE, LATERAL, DELETE USING
                ("cte.recursive", """
                    WITH RECURSIVE nums(n) AS (
                        SELECT 1
                        UNION ALL
                        SELECT n + 1 FROM nums WHERE n < 5
                    )
                    SELECT sum(n) FROM nums
                """),
                ("cte.data_modifying", """
                    WITH ins AS (
                        INSERT INTO orders VALUES (105, 2, '15.0000', 'open') RETURNING id, amount
                    )
                    SELECT id, amount FROM ins
                """),
                ("query.lateral", """
                    SELECT u.email, top_o.amount
                    FROM users u
                    LEFT JOIN LATERAL (
                        SELECT o.amount FROM orders o WHERE o.user_id = u.id ORDER BY o.amount DESC LIMIT 1
                    ) top_o ON true
                    ORDER BY u.id
                """),
                ("dml.delete_using", """
                    DELETE FROM orders o
                    USING (VALUES (105)) AS d(id)
                    WHERE o.id = d.id
                    RETURNING o.id
                """),

                # 7. Full-Text Search & Clock Monotonicity
                ("fts.basic_match", """
                    SELECT to_tsvector('english', 'Fast branching postgres database')
                           @@ plainto_tsquery('english', 'postgres branching')
                """),
                ("clock.now_not_warped_by_future_row", """
                    CREATE TABLE future_events (id int PRIMARY KEY, expires_at timestamptz NOT NULL);
                """),
                ("clock.insert_future_ts", """
                    INSERT INTO future_events VALUES (1, '2099-01-01T00:00:00Z');
                """),
                ("clock.verify_now_before_2050", """
                    SELECT now() < '2050-01-01T00:00:00Z'::timestamptz
                """),

                # 8. Fail-Closed SQLSTATE Error Parity
                ("err.unique_23505", "INSERT INTO users (email, tier) VALUES ('alice@example.com', 'free')", True),
                ("err.check_23514", "INSERT INTO users (email, tier) VALUES ('bad@example.com', 'invalid')", True),
                ("err.not_null_23502", "INSERT INTO users (email, tier) VALUES (NULL, 'free')", True),
                ("err.fk_23503", "INSERT INTO orders VALUES (999, 9999, '1.00', 'open')", True),
                ("err.div_zero_22012", "SELECT 1 / 0", True),
                ("err.undef_table_42P01", "SELECT * FROM does_not_exist", True),

                # 9. FK ON DELETE CASCADE
                ("dml.fk_cascade", "DELETE FROM users WHERE id = 1"),
                ("dml.fk_cascade_verify", "SELECT count(*) FROM orders WHERE user_id = 1"),

                # 10. Multi-CTE Describe + Unqualified ORDER BY Output-Column Resolution
                ("cte.multi_describe_and_order", """
                    WITH a AS (SELECT id, user_id, amount FROM orders WHERE id >= 100),
                         b AS (SELECT id, status FROM orders WHERE id >= 100),
                         c AS (
                             SELECT a.id, a.amount, b.status
                             FROM a INNER JOIN b ON b.id = a.id
                             ORDER BY id ASC
                         )
                    SELECT * FROM c ORDER BY id ASC
                """),

                # 11. Inline FK auto-naming (<table>_<col>_fkey) + ALTER TABLE DROP/ADD CASCADE
                ("ddl.fk_autoname_parent", "CREATE TABLE fk_p (id int PRIMARY KEY)"),
                ("ddl.fk_autoname_child", "CREATE TABLE fk_c (id int PRIMARY KEY, pid int REFERENCES fk_p (id))"),
                ("ddl.fk_autoname_alter", """
                    ALTER TABLE fk_c
                        DROP CONSTRAINT fk_c_pid_fkey,
                        ADD CONSTRAINT fk_c_pid_fkey FOREIGN KEY (pid) REFERENCES fk_p (id) ON DELETE CASCADE
                """),
                ("ddl.fk_autoname_seed", "INSERT INTO fk_p VALUES (1); INSERT INTO fk_c VALUES (10, 1)"),
                ("ddl.fk_autoname_cascade", "DELETE FROM fk_p WHERE id = 1"),
                ("ddl.fk_autoname_verify", "SELECT count(*) FROM fk_c"),

                # 12. TRUNCATE CASCADE + ALTER SEQUENCE + nextval() in ON CONFLICT DO UPDATE CASE
                ("ddl.seq_and_upsert_setup", """
                    CREATE SEQUENCE v54_seq START 10;
                    ALTER SEQUENCE v54_seq MAXVALUE 1000 NO CYCLE;
                    CREATE TABLE v54_items (k text PRIMARY KEY, seq bigint, confirmed boolean NOT NULL);
                    INSERT INTO v54_items VALUES ('a', NULL, false);
                """),
                ("dml.upsert_case_nextval", """
                    INSERT INTO v54_items VALUES ('a', NULL, true)
                    ON CONFLICT (k) DO UPDATE SET
                        confirmed = excluded.confirmed,
                        seq = CASE WHEN excluded.confirmed AND NOT v54_items.confirmed
                                   THEN nextval('v54_seq') ELSE v54_items.seq END
                    RETURNING k, seq, confirmed
                """),
                ("ddl.alter_seq_restart", "ALTER SEQUENCE v54_seq RESTART WITH 50; SELECT nextval('v54_seq')"),
                ("dml.truncate_cascade", "INSERT INTO fk_p VALUES (2); INSERT INTO fk_c VALUES (20, 2); TRUNCATE fk_p CASCADE"),
                ("dml.truncate_verify", "SELECT count(*) FROM fk_c"),

                # 13. Catalog parity (datetime_precision, is_identity, pg_roles, pg_stat_user_tables, pg_constraint.conindid)
                ("cat.info_schema_cols", """
                    SELECT column_name, is_identity
                    FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'fk_p' AND datetime_precision IS NULL
                    ORDER BY ordinal_position
                """),
                ("cat.pg_stat_user_tables", """
                    SELECT relname FROM pg_stat_user_tables
                    WHERE schemaname = 'public' AND relname = 'fk_p' AND n_tup_ins >= 0 AND n_tup_upd >= 0 AND n_tup_del >= 0
                """),
                ("cat.pg_constraint_conindid", """
                    SELECT conname, (conindid > 0) AS has_ind
                    FROM pg_constraint
                    WHERE conname = 'fk_p_pkey'
                """),

                # 14. Top-level UNION ALL, CTE UNION ALL, RESET <guc>, RIGHT/FULL JOIN, ::regclass index, info_schema identity/collation
                ("setop.top_union_all", """
                    SELECT id FROM users WHERE id = 2
                    UNION ALL
                    SELECT id FROM users WHERE id = 3
                """),
                ("cte.union_all_in_subq", """
                    WITH a AS (SELECT id FROM users WHERE id = 2),
                         b AS (SELECT id FROM users WHERE id = 3),
                         c AS (SELECT * FROM a UNION ALL SELECT * FROM b)
                    SELECT u.id, o.id AS oid
                    FROM users u INNER JOIN orders o ON o.user_id = u.id
                    WHERE u.id IN (SELECT DISTINCT id FROM c)
                    ORDER BY u.id, o.id
                """),
                ("guc.reset_lock_timeout", "SET lock_timeout = '5s'; RESET lock_timeout; SHOW lock_timeout"),
                ("join.right_and_full", """
                    WITH l(k, lv) AS (VALUES (1, 'a'), (2, 'b')),
                         r(k, rv) AS (VALUES (2, 'x'), (3, 'y'))
                    SELECT l.k AS lk, r.k AS rk, l.lv, r.rv
                    FROM l FULL OUTER JOIN r ON l.k = r.k
                    ORDER BY COALESCE(l.k, r.k)
                """),
                ("cat.regclass_index", """
                    SELECT relname FROM pg_class WHERE oid = 'public.fk_p_pkey'::regclass
                """),
                ("cat.info_schema_identity_collation", """
                    SELECT column_name, identity_generation, is_generated, collation_name
                    FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'fk_p'
                    ORDER BY ordinal_position
                """),

                # 15. v0.5.6-beta: CHECK BETWEEN LEAST/GREATEST, parenthesized UNION ALL, percentile_cont, row-value subq, bool_and/or, multi DROP TABLE
                ("ddl.check_between_least_greatest", """
                    CREATE TABLE v56_chk (
                        id int PRIMARY KEY,
                        price int NOT NULL,
                        taken int NOT NULL,
                        CONSTRAINT v56_taken_chk CHECK (taken BETWEEN LEAST(0, price) AND GREATEST(0, price))
                    );
                    INSERT INTO v56_chk VALUES (1, 100, 50);
                """),
                ("err.check_between_23514", "UPDATE v56_chk SET taken = 101 WHERE id = 1", True),
                ("setop.paren_union_all_limit", """
                    SELECT * FROM (
                        (SELECT id FROM users ORDER BY id ASC LIMIT 1)
                        UNION ALL
                        (SELECT id FROM users ORDER BY id DESC LIMIT 1)
                    ) u ORDER BY id ASC
                """),
                ("agg.percentile_and_bool", """
                    SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY x) AS med,
                           bool_and(x > 0) AS all_pos,
                           bool_or(x = 30) AS has_30
                    FROM (VALUES (10), (20), (30), (40)) AS t(x)
                """),
                ("subq.row_value_eq", """
                    SELECT id FROM orders
                    WHERE (id, user_id) = (SELECT id, user_id FROM orders WHERE id = 102)
                """),
                ("ddl.multi_drop_table", """
                    CREATE TABLE v56_a (id int);
                    CREATE TABLE v56_b (id int);
                    DROP TABLE IF EXISTS v56_a, v56_b CASCADE;
                """),
                ("cat.pg_extension_and_format_type", """
                    SELECT format_type(20, -1), pg_is_in_recovery()
                """),

                # 16. v0.5.7-beta: CREATE TEMP TABLE AS SELECT, TABLESAMPLE, CREATE TYPE ENUM + pg_enum, math/string/array/jsonb functions
                ("ddl.ctas_temp_table", """
                    CREATE TEMP TABLE v57_tmp ON COMMIT PRESERVE ROWS AS
                    SELECT id, email FROM users WHERE id >= 2 ORDER BY id;
                    SELECT id, email FROM v57_tmp ORDER BY id;
                """),
                ("query.tablesample", """
                    SELECT count(*) FROM v57_tmp TABLESAMPLE SYSTEM (100)
                """),
                ("ddl.enum_and_pg_enum", """
                    CREATE TYPE v57_status AS ENUM ('draft', 'live');
                    ALTER TYPE v57_status ADD VALUE IF NOT EXISTS 'archived';
                    SELECT count(*) >= 0 FROM pg_enum;
                """),
                ("func.math_string_array_jsonb", """
                    SELECT abs(-42), ceil(2.3), floor(2.7), round(2.5), trunc(2.9),
                           substr('postgresql', 5, 3), trim('  hi  '),
                           array_length(ARRAY['a','b','c'], 1),
                           array_to_string(ARRAY['x','y'], '-'),
                           jsonb_build_array(1, 'two', true)
                """),
            ]

            for item in cases:
                name, sql = item[0], item[1]
                expect_err = item[2] if len(item) > 2 else False
                try:
                    msg = run_case(cpg, cv, name, sql, expect_error=expect_err)
                    passed += 1
                    print(f"  ✓ {name}: {msg}")
                except AssertionError as e:
                    failed += 1
                    print(f"  ✗ {e}", file=sys.stderr)

            # 10. Streaming COPY FROM STDIN (CSV + TEXT) on both engines
            try:
                csv_data = "id,user_id,amount,status\n201,2,33.3300,paid\n202,3,66.6700,paid\n"
                for cur in (cpg, cv):
                    with cur.copy("COPY orders (id, user_id, amount, status) FROM STDIN WITH (FORMAT csv, HEADER true)") as cp:
                        cp.write(csv_data)
                msg = run_case(cpg, cv, "copy.csv_verify", "SELECT id, amount, status FROM orders WHERE id >= 200 ORDER BY id")
                passed += 1
                print(f"  ✓ copy.csv_verify: {msg}")
            except Exception as e:
                failed += 1
                print(f"  ✗ copy.csv_verify: {e}", file=sys.stderr)

            # 11. Transaction + SAVEPOINT parity
            try:
                for conn in (pg_conn, v_conn):
                    conn.autocommit = False
                    with conn.cursor() as cur:
                        cur.execute("INSERT INTO orders VALUES (301, 2, '12.0000', 'open')")
                        cur.execute("SAVEPOINT sp_diff")
                        cur.execute("INSERT INTO orders VALUES (302, 2, '99.0000', 'open')")
                        cur.execute("ROLLBACK TO SAVEPOINT sp_diff")
                    conn.commit()
                    conn.autocommit = True
                msg = run_case(cpg, cv, "tx.savepoint_verify", "SELECT id FROM orders WHERE id >= 300 ORDER BY id")
                passed += 1
                print(f"  ✓ tx.savepoint_verify: {msg}")
            except Exception as e:
                failed += 1
                print(f"  ✗ tx.savepoint_verify: {e}", file=sys.stderr)

            # 12. v0.5.8-beta generic PG parity: interval cast, queryable sequence, OVERRIDING SYSTEM VALUE,
            #     ON CONFLICT intra-batch 21000, strict int cast 22P02, ON COMMIT DROP,
            #     FOR EACH STATEMENT REFERENCING NEW/OLD TABLE, correlated LATERAL on derived table,
            #     current_user, overflowing NUMERIC literal
            v58_cases = [
                ("v58.interval_cast", "SELECT ('2025-01-01 00:00:00+00'::timestamptz + '30 minutes'::interval) = '2025-01-01 00:30:00+00'::timestamptz"),
                ("v58.current_user_nonempty", "SELECT length(current_user) > 0, length(session_user) > 0"),
                ("v58.numeric_i64_overflow", "SELECT 99999999999999999999 > 1000000000"),
                ("v58.strict_int_22P02", "INSERT INTO users (id, email) VALUES ('not_a_number', 'bad@example.com')", True),
                ("v58.upsert_intrabatch_21000", """
                    INSERT INTO orders (id, user_id, amount, status)
                    VALUES (901, 2, '1.0000', 'open'), (901, 2, '2.0000', 'paid')
                    ON CONFLICT (id) DO UPDATE SET status = EXCLUDED.status
                """, True),
                ("v58.chr_and_current_setting", "SELECT chr(124), current_setting('standard_conforming_strings')"),
                ("v58.regnamespace", "SELECT 'public'::regnamespace::int"),
                ("v58.like_escape_backslash", r"SELECT '100%_real' ILIKE '%\%\_real%' ESCAPE '\', '100X_real' ILIKE '%\%\_real%' ESCAPE '\', '100%x' LIKE '100%x' ESCAPE ''"),
                ("v58.like_escape_bad_22025", "SELECT 'abc' LIKE 'a%' ESCAPE '!!'", True),
                ("v58.correlated_lateral_derived", """
                    SELECT base.uid, lat.top_amt
                    FROM (SELECT id AS uid FROM users WHERE id <= 2 ORDER BY id) base
                    CROSS JOIN LATERAL (
                        SELECT max(o.amount) AS top_amt FROM orders o WHERE o.user_id = base.uid
                    ) lat
                    ORDER BY base.uid
                """),
            ]
            for item in v58_cases:
                name, sql = item[0], item[1]
                expect_err = item[2] if len(item) > 2 else False
                try:
                    msg = run_case(cpg, cv, name, sql, expect_error=expect_err)
                    passed += 1
                    print(f"  ✓ {name}: {msg}")
                except AssertionError as e:
                    failed += 1
                    print(f"  ✗ {e}", file=sys.stderr)

            # Queryable sequence + OVERRIDING SYSTEM VALUE
            try:
                for cur in (cpg, cv):
                    cur.execute("CREATE SEQUENCE v58_seq START 42")
                    cur.execute("SELECT nextval('v58_seq')")
                    cur.execute("CREATE TABLE v58_id (id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY, tag text)")
                    cur.execute("INSERT INTO v58_id (id, tag) OVERRIDING SYSTEM VALUE VALUES (77, 'explicit')")
                msg1 = run_case(cpg, cv, "v58.seq_queryable", "SELECT last_value, is_called FROM v58_seq")
                msg2 = run_case(cpg, cv, "v58.overriding_system_value", "SELECT id, tag FROM v58_id")
                passed += 2
                print(f"  ✓ v58.seq_queryable: {msg1}")
                print(f"  ✓ v58.overriding_system_value: {msg2}")
            except Exception as e:
                failed += 1
                print(f"  ✗ v58.seq_or_identity: {e}", file=sys.stderr)

            # ON COMMIT DROP
            try:
                for conn in (pg_conn, v_conn):
                    conn.autocommit = False
                    with conn.cursor() as cur:
                        cur.execute("CREATE TEMP TABLE v58_tmp (k int) ON COMMIT DROP")
                        cur.execute("INSERT INTO v58_tmp VALUES (1)")
                    conn.commit()
                    conn.autocommit = True
                msg = run_case(cpg, cv, "v58.on_commit_drop", "SELECT * FROM v58_tmp", expect_error=True)
                passed += 1
                print(f"  ✓ v58.on_commit_drop: {msg}")
            except Exception as e:
                failed += 1
                print(f"  ✗ v58.on_commit_drop: {e}", file=sys.stderr)

            # FOR EACH STATEMENT REFERENCING NEW TABLE / OLD TABLE
            try:
                stmt_trig_ddl = """
                    CREATE TABLE v58_src (id int PRIMARY KEY, val text);
                    CREATE TABLE v58_audit (op text, k int);
                    CREATE FUNCTION v58_log_ins() RETURNS trigger LANGUAGE plpgsql AS $$
                    BEGIN
                        INSERT INTO v58_audit (op, k) SELECT 'I', id FROM new_rows;
                        RETURN NULL;
                    END;
                    $$;
                    CREATE FUNCTION v58_log_del() RETURNS trigger LANGUAGE plpgsql AS $$
                    BEGIN
                        INSERT INTO v58_audit (op, k) SELECT 'D', id FROM old_rows;
                        RETURN NULL;
                    END;
                    $$;
                    CREATE TRIGGER v58_t_ins AFTER INSERT ON v58_src
                        REFERENCING NEW TABLE AS new_rows FOR EACH STATEMENT EXECUTE FUNCTION v58_log_ins();
                    CREATE TRIGGER v58_t_del AFTER DELETE ON v58_src
                        REFERENCING OLD TABLE AS old_rows FOR EACH STATEMENT EXECUTE FUNCTION v58_log_del();
                    INSERT INTO v58_src VALUES (1, 'a'), (2, 'b');
                    DELETE FROM v58_src WHERE id = 1;
                """
                for cur in (cpg, cv):
                    cur.execute(stmt_trig_ddl)
                msg = run_case(cpg, cv, "v58.stmt_transition_triggers", "SELECT op, k FROM v58_audit ORDER BY op, k")
                passed += 1
                print(f"  ✓ v58.stmt_transition_triggers: {msg}")
            except Exception as e:
                failed += 1
                print(f"  ✗ v58.stmt_transition_triggers: {e}", file=sys.stderr)

            # ALTER TABLE ... ADD CONSTRAINT ... UNIQUE USING INDEX + pg_constraint + ON CONFLICT
            try:
                uniq_idx_stmts = [
                    "CREATE TABLE v58_u (a int NOT NULL, b text NOT NULL, v int NOT NULL)",
                    "CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS v58_u_ab_idx ON v58_u (a, b)",
                    "ALTER TABLE v58_u ADD CONSTRAINT v58_u_ab_idx UNIQUE USING INDEX v58_u_ab_idx",
                    "INSERT INTO v58_u VALUES (1, 'x', 10)",
                    "INSERT INTO v58_u VALUES (1, 'x', 20) ON CONFLICT (a, b) DO UPDATE SET v = EXCLUDED.v",
                ]
                for cur in (cpg, cv):
                    for st in uniq_idx_stmts:
                        cur.execute(st)
                msg1 = run_case(cpg, cv, "v58.unique_using_index_upsert", "SELECT a, b, v FROM v58_u")
                msg2 = run_case(cpg, cv, "v58.unique_using_index_pg_constraint", "SELECT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'v58_u_ab_idx' AND conrelid = to_regclass('v58_u'))")
                passed += 2
                print(f"  ✓ v58.unique_using_index_upsert: {msg1}")
                print(f"  ✓ v58.unique_using_index_pg_constraint: {msg2}")
            except Exception as e:
                failed += 1
                print(f"  ✗ v58.unique_using_index: {e}", file=sys.stderr)

            # v0.5.9 River OSS dogfooding parity cases
            v59_cases = [
                (
                    "v59.case_bool_oid",
                    "SELECT CASE WHEN to_regclass('v58_u') IS NULL THEN false ELSE true END, CASE WHEN to_regclass('no_such_tbl') IS NULL THEN false ELSE true END",
                    False,
                    None,
                ),
                (
                    "v59.target_srf_unnest_and_series",
                    "SELECT unnest(ARRAY[10, 20, 30]::bigint[]), generate_series(1, 3)",
                    False,
                    None,
                ),
                (
                    "v59.string_to_array",
                    "SELECT string_to_array('a,b,,d', ','), string_to_array('', ','), string_to_array('x,NULL,y', ',', 'NULL')",
                    False,
                    None,
                ),
                (
                    "v59.array_slicing",
                    "SELECT (ARRAY['a','b','c','d'])[2:3], (ARRAY['a','b','c','d'])[2:], (ARRAY['a','b','c','d'])[:2], (ARRAY['a','b','c','d'])[5:]",
                    False,
                    None,
                ),
                (
                    "v59.array_null_elem_unnest",
                    "SELECT unnest('{foo,NULL,bar}'::text[])",
                    False,
                    None,
                ),
            ]
            for name, sql, exp_err, params in v59_cases:
                try:
                    msg = run_case(cpg, cv, name, sql, expect_error=exp_err, params=params)
                    passed += 1
                    print(f"  ✓ {name}: {msg}")
                except Exception as e:
                    failed += 1
                    print(f"  ✗ {name}: {e}", file=sys.stderr)

            # Schema-qualified DROP FUNCTION, INSERT...SELECT unnest RETURNING, empty-table 42703,
            # search_path + nextval(::regclass), ON CONFLICT WHERE, and CTE pg_notify
            try:
                river_ddl = [
                    "CREATE SCHEMA v59_sch",
                    "CREATE FUNCTION v59_sch.v59_fn() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RETURN NEW; END; $$",
                    "DROP FUNCTION v59_sch.v59_fn",
                    "CREATE TABLE v59_sch.mig (id bigserial PRIMARY KEY, version bigint NOT NULL, ukey text)",
                    "CREATE UNIQUE INDEX v59_mig_ukey ON v59_sch.mig (ukey) WHERE ukey IS NOT NULL",
                    "CREATE TABLE v59_sch.empty_t (id int PRIMARY KEY)",
                ]
                for cur in (cpg, cv):
                    for st in river_ddl:
                        cur.execute(st)

                msg_ins = run_case(
                    cpg, cv, "v59.insert_select_unnest_returning",
                    "INSERT INTO v59_sch.mig (version) SELECT unnest(%s::bigint[]) RETURNING id, version",
                    params=([1, 2, 3],),
                )
                msg_empty = run_case(
                    cpg, cv, "v59.empty_table_undef_col_42703",
                    "SELECT nonexistent_col FROM v59_sch.empty_t",
                    expect_error=True,
                )
                for cur in (cpg, cv):
                    cur.execute("SET search_path TO 'v59_sch'")
                msg_sp = run_case(
                    cpg, cv, "v59.search_path_select_and_regclass_nextval",
                    "INSERT INTO mig (id, version, ukey) SELECT coalesce(nullif(0, 0), nextval('\"v59_sch\".mig_id_seq'::regclass)), 4, 'k1' ON CONFLICT (ukey) WHERE ukey IS NOT NULL DO NOTHING RETURNING id, version, ukey",
                )
                msg_conf = run_case(
                    cpg, cv, "v59.on_conflict_partial_where",
                    "INSERT INTO mig (version, ukey) VALUES (5, 'k1') ON CONFLICT (ukey) WHERE ukey IS NOT NULL DO NOTHING RETURNING version",
                )
                msg_notify = run_case(
                    cpg, cv, "v59.cte_relational_pg_notify",
                    "WITH t AS (SELECT unnest(ARRAY['ch1', 'ch2']) AS ch, unnest(ARRAY['p1', 'p2']) AS pay) SELECT pg_notify(ch, pay) FROM t",
                )
                for cur in (cpg, cv):
                    cur.execute("SET search_path TO public")
                passed += 5
                print(f"  ✓ v59.insert_select_unnest_returning: {msg_ins}")
                print(f"  ✓ v59.empty_table_undef_col_42703: {msg_empty}")
                print(f"  ✓ v59.search_path_select_and_regclass_nextval: {msg_sp}")
                print(f"  ✓ v59.on_conflict_partial_where: {msg_conf}")
                print(f"  ✓ v59.cte_relational_pg_notify: {msg_notify}")
            except Exception as e:
                failed += 1
                print(f"  ✗ v59.river_workflow: {e}", file=sys.stderr)

            # v0.5.9 Kysely + SQLAlchemy/Alembic dogfooding parity cases
            try:
                kysely_ddl = [
                    "CREATE TABLE v59_owners (id int PRIMARY KEY, name text NOT NULL, manager_id int)",
                    "CREATE TABLE v59_pets (id int PRIMARY KEY, owner_id int NOT NULL REFERENCES v59_owners(id), name text NOT NULL, CONSTRAINT v59_pets_name_u UNIQUE (name) DEFERRABLE INITIALLY DEFERRED)",
                    "INSERT INTO v59_owners VALUES (1, 'Alice', NULL), (2, 'Bob', 1), (3, 'Carol', 1)",
                    "INSERT INTO v59_pets VALUES (10, 1, 'Zoe'), (11, 1, 'Ace'), (12, 2, 'Max')",
                    "CREATE MATERIALIZED VIEW v59_mv AS SELECT id, name FROM v59_owners WHERE id <= 2",
                    "DROP MATERIALIZED VIEW IF EXISTS v59_mv",
                ]
                for cur in (cpg, cv):
                    for st in kysely_ddl:
                        cur.execute(st)

                extra_cases = [
                    (
                        "v59.between_symmetric",
                        "SELECT id FROM v59_owners WHERE id BETWEEN SYMMETRIC 3 AND 2 ORDER BY id",
                    ),
                    (
                        "v59.fetch_next_rows_only",
                        "SELECT name FROM v59_owners ORDER BY name OFFSET 1 ROW FETCH NEXT 2 ROWS ONLY",
                    ),
                    (
                        "v59.to_json_whole_row",
                        "SELECT o.name, to_json(p) FROM v59_owners o JOIN v59_pets p ON p.owner_id = o.id WHERE p.id = 12",
                    ),
                    (
                        "v59.json_agg_whole_row_order_by",
                        "SELECT o.name, json_agg(p ORDER BY p.name ASC) FROM v59_owners o JOIN v59_pets p ON p.owner_id = o.id GROUP BY o.name ORDER BY o.name",
                    ),
                    (
                        "v59.self_join_aliased_and_unaliased",
                        "SELECT v59_owners.name, mgr.name FROM v59_owners LEFT JOIN v59_owners AS mgr ON v59_owners.manager_id = mgr.id ORDER BY v59_owners.id",
                    ),
                    (
                        "v59.set_config_and_relational_advisory_lock",
                        "WITH cfg AS (SELECT set_config('application_name', 'vein_test', false) AS v) SELECT v, pg_try_advisory_lock(987654321), pg_advisory_unlock(987654321) FROM cfg",
                    ),
                    (
                        "v59.from_srf_unnest_and_generate_subscripts",
                        "SELECT id, unnest(ARRAY[name, name || '!']) AS n, generate_subscripts(ARRAY[name, name || '!'], 1) AS ord FROM v59_owners WHERE id <= 2 ORDER BY id, ord",
                    ),
                    (
                        "v59.pg_catalog_type_and_attr_cols",
                        "SELECT typname, typdelim, typcollation FROM pg_catalog.pg_type WHERE typname = 'int8'",
                    ),
                    (
                        "v59.pg_catalog_self_join_namespace",
                        "SELECT c.relname FROM pg_catalog.pg_class c LEFT JOIN pg_catalog.pg_namespace AS nsp_ref ON nsp_ref.oid = 0 JOIN pg_catalog.pg_namespace ON pg_catalog.pg_namespace.oid = c.relnamespace WHERE c.relname = 'v59_owners'",
                    ),
                    (
                        "v59.pg_catalog_tablespace_and_access_method",
                        "SELECT current_setting('default_table_access_method'), (SELECT spcname FROM pg_catalog.pg_tablespace WHERE spcname = 'pg_default')",
                    ),
                ]
                for name, sql in extra_cases:
                    msg = run_case(cpg, cv, name, sql)
                    passed += 1
                    print(f"  ✓ {name}: {msg}")
            except Exception as e:
                failed += 1
                print(f"  ✗ v59.kysely_sqlalchemy: {e}", file=sys.stderr)

            # v0.6.0 First-class ENUMs + Drizzle/Prisma catalog & SQL parity cases
            try:
                v60_ddl = [
                    "CREATE TYPE v60_role AS ENUM ('admin', 'member')",
                    "ALTER TYPE v60_role ADD VALUE 'owner' BEFORE 'admin'",
                    "ALTER TYPE v60_role ADD VALUE 'guest' AFTER 'member'",
                    "ALTER TYPE v60_role ADD VALUE IF NOT EXISTS 'admin'",
                    'CREATE TABLE "V60Account" (id serial PRIMARY KEY, email text NOT NULL UNIQUE, role v60_role NOT NULL DEFAULT \'member\', tags v60_role[])',
                    'CREATE TABLE "V60Note" (id serial PRIMARY KEY, account_id int NOT NULL REFERENCES "V60Account"(id) ON DELETE CASCADE, body text NOT NULL)',
                    'INSERT INTO "V60Account" (email, role, tags) VALUES (\'a@example.com\', \'admin\', ARRAY[\'owner\', \'admin\']::v60_role[])',
                    'INSERT INTO "V60Note" (account_id, body) VALUES (1, \'hello\')',
                ]
                for cur in (cpg, cv):
                    for st in v60_ddl:
                        cur.execute(st)

                v60_cases = [
                    (
                        "v60.enum_pg_enum_order",
                        "SELECT e.enumlabel FROM pg_catalog.pg_enum e JOIN pg_catalog.pg_type t ON e.enumtypid = t.oid WHERE t.typname = 'v60_role' ORDER BY e.enumsortorder",
                        False,
                    ),
                    (
                        "v60.enum_pg_type_visible",
                        "SELECT t.typname, t.typtype, t.typcategory, pg_catalog.pg_type_is_visible(t.oid) FROM pg_catalog.pg_type t WHERE t.typname = 'v60_role'",
                        False,
                    ),
                    (
                        "v60.enum_format_type_and_info_schema",
                        'SELECT a.attname, format_type(a.atttypid, a.atttypmod), c.data_type, c.udt_name FROM pg_catalog.pg_attribute a JOIN pg_catalog.pg_class cls ON cls.oid = a.attrelid JOIN information_schema.columns c ON c.table_name = cls.relname AND c.column_name = a.attname WHERE cls.relname = \'V60Account\' AND a.attnum > 0 ORDER BY a.attnum',
                        False,
                    ),
                    (
                        "v60.enum_invalid_scalar_22P02",
                        'INSERT INTO "V60Account" (email, role) VALUES (\'bad@example.com\', \'bogus\')',
                        True,
                    ),
                    (
                        "v60.enum_invalid_array_elem_22P02",
                        'INSERT INTO "V60Account" (email, role, tags) VALUES (\'bad2@example.com\', \'member\', ARRAY[\'member\', \'bogus\']::v60_role[])',
                        True,
                    ),
                    (
                        "v60.enum_invalid_cast_22P02",
                        "SELECT 'bogus'::v60_role",
                        True,
                    ),
                    (
                        "v60.empty_select_exists",
                        'SELECT EXISTS (SELECT FROM "V60Account" WHERE role = \'admin\')',
                        False,
                    ),
                    (
                        "v60.bitwise_and_or",
                        "SELECT (5 & 1) = 1, (4 & 1) = 1, (4 | 2)",
                        False,
                    ),
                    (
                        "v60.join_using_unqualified",
                        "SELECT constraint_type, constraint_schema FROM information_schema.table_constraints tc JOIN information_schema.constraint_column_usage ccu USING (constraint_schema, constraint_name) WHERE tc.table_name = 'V60Note' AND constraint_schema = 'public' AND tc.constraint_type IN ('PRIMARY KEY', 'FOREIGN KEY') ORDER BY constraint_type",
                        False,
                    ),
                    (
                        "v60.srf_binary_expr_generate_subscripts",
                        "SELECT unnest(ARRAY['x', 'y']), generate_subscripts(ARRAY['x', 'y'], 1) + 1",
                        False,
                    ),
                    (
                        "v60.cte_with_pg_catalog",
                        "WITH rels AS (SELECT oid, relname, relnamespace FROM pg_catalog.pg_class WHERE relname = 'V60Account') SELECT r.relname, n.nspname FROM rels r JOIN pg_catalog.pg_namespace n ON n.oid = r.relnamespace",
                        False,
                    ),
                    (
                        "v60.quoted_camel_fk_cascade_delete",
                        'DELETE FROM "V60Account" WHERE id = 1 RETURNING email',
                        False,
                    ),
                    (
                        "v60.quoted_camel_fk_cascade_verify",
                        'SELECT count(*) FROM "V60Note"',
                        False,
                    ),
                ]
                for name, sql, expect_err in v60_cases:
                    msg = run_case(cpg, cv, name, sql, expect_error=expect_err)
                    passed += 1
                    print(f"  ✓ {name}: {msg}")
            except Exception as e:
                failed += 1
                print(f"  ✗ v60.enum_drizzle_prisma: {e}", file=sys.stderr)

        print(f"\n=== PG 18 DIFFERENTIAL PARITY SUMMARY: {passed}/{passed + failed} PASSED (0-diff vs PostgreSQL 18) ===")
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=3)
        except subprocess.TimeoutExpired:
            srv.kill()
        with psycopg.connect(host="127.0.0.1", port=PG18_PORT, dbname="postgres", user=PG18_USER, autocommit=True) as admin:
            admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")

    sys.exit(0 if failed == 0 else 1)


if __name__ == "__main__":
    main()
