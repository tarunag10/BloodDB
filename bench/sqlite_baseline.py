#!/usr/bin/env python3
"""SQLite (mature C engine) column for the same workloads.

Uses Python's bundled sqlite3 on an in-memory database for the transactional and query
workloads (so the comparison is CPU/storage-engine work, not fsync latency), except the
WAL replay row: a file database in WAL mode with autocheckpoint off is built, then a
second connection is opened and queried to time SQLite reading/recovering the WAL.
"""
import json
import os
import sqlite3
import sys
import tempfile
import time


def run(n, lookup_only=False):
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE bench (id INTEGER PRIMARY KEY, v INTEGER)")

    t0 = time.perf_counter_ns()
    con.execute("BEGIN")
    for i in range(n):
        con.execute("INSERT INTO bench VALUES (?, ?)", (i, i))
    con.commit()
    t1 = time.perf_counter_ns()
    insert_txn_ns = t1 - t0

    t0 = time.perf_counter_ns()
    hits = 0
    cur = con.cursor()
    for i in range(n):
        cur.execute("SELECT v FROM bench WHERE id = ?", (i,))
        if cur.fetchone() is not None:
            hits += 1
    t1 = time.perf_counter_ns()
    lookup_ns = t1 - t0

    auto_ns = scan_ns = upd_ns = replay_ns = scan_rows = 0
    upd_count = 0
    if not lookup_only:
        span = n - 100 if n > 100 else 1
        t0 = time.perf_counter_ns()
        for i in range(n):
            start = i % span
            rows = cur.execute(
                "SELECT id, v FROM bench WHERE id >= ? ORDER BY id LIMIT 100", (start,)
            ).fetchall()
            scan_rows += len(rows)
        t1 = time.perf_counter_ns()
        scan_ns = t1 - t0

        upd_count = min(n, 50000)
        t0 = time.perf_counter_ns()
        con.execute("BEGIN")
        for i in range(upd_count):
            con.execute("UPDATE bench SET v = ? WHERE id = ?", (i + 1000000, i))
        con.commit()
        t1 = time.perf_counter_ns()
        upd_ns = t1 - t0

        auto = sqlite3.connect(":memory:")
        auto.execute("CREATE TABLE bench (id INTEGER PRIMARY KEY, v INTEGER)")
        t0 = time.perf_counter_ns()
        for i in range(n):
            auto.execute("INSERT INTO bench VALUES (?, ?)", (i, i))
        t1 = time.perf_counter_ns()
        auto_ns = t1 - t0

        # WAL-mode file db; keep first connection open so the WAL is not checkpointed away,
        # then time opening a second connection and reading through the WAL.
        tmpd = tempfile.mkdtemp(prefix="blooddb-sqlite-")
        path = os.path.join(tmpd, "bench.db")
        c1 = sqlite3.connect(path)
        c1.execute("PRAGMA journal_mode=WAL")
        c1.execute("PRAGMA synchronous=OFF")
        c1.execute("PRAGMA wal_autocheckpoint=0")
        c1.execute("CREATE TABLE bench (id INTEGER PRIMARY KEY, v INTEGER)")
        c1.execute("BEGIN")
        for i in range(n):
            c1.execute("INSERT INTO bench VALUES (?, ?)", (i, i))
        c1.commit()
        t0 = time.perf_counter_ns()
        c2 = sqlite3.connect(path)
        cnt = c2.execute("SELECT count(*) FROM bench").fetchone()[0]
        t1 = time.perf_counter_ns()
        replay_ns = t1 - t0
        assert cnt == n
        c2.close()
        c1.close()
        for f in ("bench.db", "bench.db-wal", "bench.db-shm"):
            try:
                os.remove(os.path.join(tmpd, f))
            except OSError:
                pass
        os.rmdir(tmpd)
    con.close()

    return {
        "n": n,
        "insert_txn_ns": insert_txn_ns,
        "insert_autocommit_ns": auto_ns,
        "lookup_ns": lookup_ns,
        "range_scan_ns": scan_ns,
        "update_ns": upd_ns,
        "wal_replay_ns": replay_ns,
        "hits": hits,
        "scanned_rows": scan_rows,
        "updates": upd_count,
        "lookup_only": lookup_only,
    }


def main():
    args = list(sys.argv[1:])
    lookup_only = "--lookup-only" in args
    args = [a for a in args if a != "--lookup-only"]
    n = int(args[0]) if args else 50000
    print(json.dumps(run(n, lookup_only)))


if __name__ == "__main__":
    main()
