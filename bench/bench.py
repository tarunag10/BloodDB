#!/usr/bin/env python3
"""Runs BloodDB, the same-algorithm Python baseline, and SQLite on the same workloads.

Usage (from repo root, after `blood build blood_db.main -o app`):
    python3 bench/bench.py [--runs 3] [--lookup-runs 1] [--n 50000] [--lookup-n 200000]

Prints a markdown table of medians and writes bench/results.json with machine info,
raw runs, medians, and speedups (Python ms / Blood ms), plus honest loss markers.
"""
import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def cpu_model():
    try:
        with open("/proc/cpuinfo", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "unknown"


def run_json(cmd):
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if p.returncode != 0:
        raise SystemExit(f"command failed ({p.returncode}): {' '.join(cmd)}\n{p.stderr}\n{p.stdout}")
    line = p.stdout.strip().splitlines()[-1]
    try:
        return json.loads(line)
    except json.JSONDecodeError as e:
        raise SystemExit(f"bad JSON from {' '.join(cmd)}: {e}\n{line}")


def check(res, n, lookup_only):
    assert res["n"] == n, (res["n"], n)
    assert res["hits"] == n, (res["hits"], n)
    if not lookup_only:
        want_scan = n * 100
        assert res["scanned_rows"] == want_scan, (res["scanned_rows"], want_scan)
        assert res["updates"] == min(n, 50000), res["updates"]


def collect(runs, cmd, n, lookup_only):
    out = []
    for i in range(runs):
        res = run_json(cmd)
        check(res, n, lookup_only)
        out.append(res)
    return out


def median_ns(runs, key):
    return statistics.median(r[key] for r in runs)


WORKLOADS = [
    ("insert_txn_ns", "insert {n} rows, one txn"),
    ("insert_autocommit_ns", "insert {n} rows, autocommit"),
    ("lookup_ns", "point lookups ({n})"),
    ("range_scan_ns", "range scans ({n} x 100 rows)"),
    ("update_ns", "update {upd} rows, one txn"),
    ("wal_replay_ns", "WAL replay (whole {n}-row log)"),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--lookup-runs", type=int, default=1)
    ap.add_argument("--n", type=int, default=50000)
    ap.add_argument("--lookup-n", type=int, default=200000)
    ap.add_argument("--blood", default=os.path.join(ROOT, "app"))
    args = ap.parse_args()
    n, ln = args.n, args.lookup_n
    py = sys.executable

    blood_cmd = [args.blood, "bench", str(n)]
    py_cmd = [py, os.path.join(ROOT, "bench", "baseline.py"), str(n)]
    sql_cmd = [py, os.path.join(ROOT, "bench", "sqlite_baseline.py"), str(n)]

    blood_runs = collect(args.runs, blood_cmd, n, False)
    py_runs = collect(args.runs, py_cmd, n, False)
    sql_runs = collect(args.runs, sql_cmd, n, False)

    # 200k point-lookup-only run
    look_only = "--lookup-only"
    blood_cmd2 = [args.blood, "bench", str(ln), look_only]
    py_cmd2 = [py, os.path.join(ROOT, "bench", "baseline.py"), str(ln), look_only]
    sql_cmd2 = [py, os.path.join(ROOT, "bench", "sqlite_baseline.py"), str(ln), look_only]
    blood_l = collect(args.lookup_runs, blood_cmd2, ln, True)
    py_l = collect(args.lookup_runs, py_cmd2, ln, True)
    sql_l = collect(args.lookup_runs, sql_cmd2, ln, True)

    med = {}
    rows = []
    for key, label in WORKLOADS:
        b_ms = median_ns(blood_runs, key) / 1e6
        p_ms = median_ns(py_runs, key) / 1e6
        s_ms = median_ns(sql_runs, key) / 1e6
        speed = p_ms / b_ms if b_ms > 0 else float("inf")
        upd = min(n, 50000)
        name = label.format(n=n, upd=upd)
        rows.append((name, b_ms, p_ms, s_ms, speed))
        med[key] = {"blood_ms": b_ms, "python_ms": p_ms, "sqlite_ms": s_ms, "speedup_vs_python": speed}

    b_ms = median_ns(blood_l, "lookup_ns") / 1e6
    p_ms = median_ns(py_l, "lookup_ns") / 1e6
    s_ms = median_ns(sql_l, "lookup_ns") / 1e6
    speed = p_ms / b_ms if b_ms > 0 else float("inf")
    rows.append((f"point lookups ({ln}, lookup-only)", b_ms, p_ms, s_ms, speed))
    med["lookup_only"] = {"n": ln, "blood_ms": b_ms, "python_ms": p_ms, "sqlite_ms": s_ms, "speedup_vs_python": speed}

    lines = []
    lines.append(f"Host: {cpu_model()} · {os.cpu_count()} CPUs · {platform.system()} {platform.release()} · Python {platform.python_version()}")
    lines.append("")
    lines.append("| workload | Blood ms | Python ms | SQLite ms | speedup vs Python |")
    lines.append("|---|---:|---:|---:|---:|")
    for name, b, p, s, sp in rows:
        mark = " (Blood loses)" if sp < 1.0 else ""
        lines.append(f"| {name} | {b:.2f} | {p:.2f} | {s:.2f} | {sp:.2f}x{mark} |")
    lines.append("")
    lines.append(f"Medians of {args.runs} runs (N={n}); the {ln} lookup-only row is {args.lookup_runs} run(s). Raw runs and machine info are in bench/results.json.")
    print("\n".join(lines))

    results = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "host": {
            "cpu_model": cpu_model(),
            "nproc": os.cpu_count(),
            "os": platform.platform(),
            "python": platform.python_version(),
        },
        "methodology": {
            "runs": args.runs,
            "n": n,
            "lookup_only_runs": args.lookup_runs,
            "lookup_only_n": ln,
            "blood_command": " ".join(blood_cmd),
            "python_baseline": "bench/baseline.py (4096-byte slotted B+tree pages, split, leaf chain scan, same WAL record layout, zlib.crc32)",
            "sqlite_baseline": "bench/sqlite_baseline.py (sqlite3 in-memory for txn/query workloads; WAL-mode file recovery row for WAL replay)",
            "units": "milliseconds unless suffixed _ns; speedup = python_ms / blood_ms",
        },
        "medians": med,
        "raw": {
            "blood": blood_runs,
            "python": py_runs,
            "sqlite": sql_runs,
            "blood_lookup_only": blood_l,
            "python_lookup_only": py_l,
            "sqlite_lookup_only": sql_l,
        },
    }
    out_path = os.path.join(ROOT, "bench", "results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
        f.write("\n")
    print(f"wrote {out_path}", file=sys.stderr)


if __name__ == "__main__":
    main()
