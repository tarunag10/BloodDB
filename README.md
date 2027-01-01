# BloodDB

BloodDB is a single-binary embedded transactional database written in Blood 0.0.28: a page-based B+tree storage engine over 4096-byte pages, a write-ahead log with table-driven CRC32 and crash recovery, snapshot-isolated transactions with write-write conflict detection, a small hand-written SQL parser/planner/executor, a CLI, an HTTP API, and a browser SQL console. Everything (engine, SQL, HTTP server, web UI string) is in Blood and compiled into one native binary; no runtime dependency, no CDN, no build step for the UI.

## Status

Works end-to-end (verified on this host):

- **Pager** — 4096-byte pages, page 0 header (magic, version, page size, page count, freelist, catalog root, meta root, commit seq, next LSN), allocation with free-page reuse, snapshot serialize/load, page-image apply.
- **B+tree** — slotted leaf/internal pages with explicit little-endian encoding, binary search, insert with leaf/internal splits, tombstone delete (entry removed; empty leaves stay linked), ordered `get`, and range scan via seek + leaf sibling chain. Keys are arbitrary byte strings (≤ 512 B), values inline bytes (≤ 3000 B).
- **WAL** — append-only records `[u32 len][u32 crc32][u64 lsn][u8 kind][payload]` with kinds Begin/Commit/PageImage/Abort. CRC32 is table-driven IEEE 0xEDB88320 implemented in Blood. `PageImage` carries page id + 4096 bytes. Recovery replays committed transactions only, ignores torn tails (short/truncated/bad-CRC suffix), discards Abort, and does not replay a transaction with no Commit record.
- **Transactions** — `begin/put/delete/get/commit/abort` with snapshot isolation: per-key committed version chains (baseline version at seq 0), transaction snapshot counters, read-your-writes, and typed `conflict` rejection when another transaction committed a written key after the snapshot. Abort discards the write set.
- **Catalog + rows** — catalog is itself a B+tree mapping table name → (root page, rowid counter, key kind, columns). Rows are encoded with type tags; primary keys are order-preserving big-endian i64 or TEXT bytes; tables without an explicit PK get an internal auto rowid. Table root/rowid metadata is re-persisted in the catalog when it changes.
- **SQL** — `CREATE TABLE`, `INSERT` (single/multi-row, optional column list), `SELECT` (`*`, column list, `count(*)`, `WHERE` with `AND` of comparisons, `ORDER BY col [ASC|DESC]`, `LIMIT`), `UPDATE`, `DELETE`, `EXPLAIN`. Primary-key equality and range predicates plan to B+tree point/range seeks; `ORDER BY` on the PK uses an ordered index scan; everything else is a full scan. Typed errors for unknown table/column, bad syntax, type mismatch, duplicate key, row/key/value too large; no traps on malformed SQL.
- **CLI** — `exec`, `shell` (`.`tables`, `.schema t`, `.quit`), `bench [n] [--lookup-only]`, `serve [--port N] [--data DIR]`, `help`.
- **HTTP API + UI** — `/`, `/api/exec`, `/api/tables`, `/api/tables/{t}/rows?limit=&offset=`, `/api/stats`, `/api/health`; dark SQL console with schema sidebar, example queries, Ctrl+Enter, results table, row count/ms status. Disk-backed mode loads snapshot + WAL at startup and saves after successful `/api/exec`.
- **Tests** — 16 tests: B+tree 5k shuffled insert/get/scan/delete, WAL round-trip/CRC/torn tail, transaction/abort/snapshot/conflict, reopen from snapshot and WAL, truncated-Commit recovery, SQL statements/errors/EXPLAIN, and HTTP endpoint tests.
- **Benchmark** — reproducible Blood vs same-algorithm Python vs SQLite harness with medians in `bench/results.json`.

Partial / limitations:

- **WAL durability on disk** is at file granularity: `blooddb exec`/`shell`/`serve` rewrite `snapshot` and `wal.log` with `std.sys.Fs.write` (no `fsync`, not an atomic rename); the engine itself holds the WAL in memory and crash recovery is exercised by `db_open(snapshot, wal)` in tests. Page images are logged once per committed txn (from the dirty page set), not incrementally checkpointed.
- **MVCC history is in memory.** Snapshot isolation holds among live transactions; after reopen only the latest committed state exists (version chains are rebuilt lazily on the next write, with a baseline at seq 0).
- **Delete does not merge or rebalance** internal/leaf pages; it removes the entry and keeps empty leaves in the sibling chain.
- **Inline values only:** SQL rows are limited to 3000 bytes (single page); no overflow pages. Keys ≤ 512 B. No multi-column PK.
- **SQL subset:** no `OR`/parentheses in `WHERE`, no JOIN/GROUP BY/HAVING, no subqueries, no `BEGIN`/`COMMIT` SQL statements (each statement/`exec` auto-commits; the engine txn API is used directly), no NULL three-valued logic (NULL sorts lowest; comparisons use a total order), no secondary indexes, no ALTER/DROP. Identifiers are case-sensitive; keywords are case-insensitive.
- **HTTP** is single-process, single mutex around the engine; no auth/TLS, no streaming, `LIMIT` capped at 1000 for `/rows`.
- **EXPLAIN** is a human-readable text plan, not a cost model.

Not done yet: 64 KiB values via overflow pages; leaf/internal merge on delete; fsync/append-only server WAL and atomic snapshot swap; multi-process locking; SQL transactions with explicit `BEGIN/COMMIT`; `OR`/JOINs; secondary indexes; persisted MVCC history; concurrent multi-table snapshot tests beyond the engine-level cases.

## Quickstart

```sh
export PATH="$HOME/.blood/bin:$PATH"
export BLOOD_CC=$HOME/.local/clang18/bin/clang

blood check                      # ok: check
blood test                       # 16 tests green (engine + SQL + HTTP)
blood build blood_db.main -o app # produces ./app
```

CLI:

```sh
./app exec "CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT, n INTEGER)" --data /tmp/bdb
./app exec "INSERT INTO t VALUES (1, 'ada', 10), (2, 'bob', 7)" --data /tmp/bdb
./app exec "SELECT id, name, n FROM t WHERE id = 2" --data /tmp/bdb
./app exec "SELECT * FROM t WHERE n > 5 ORDER BY id DESC LIMIT 5" --data /tmp/bdb --json
./app exec "EXPLAIN SELECT * FROM t WHERE id = 1" --data /tmp/bdb
printf "SELECT * FROM t;\n.tables\n.schema t\n.quit\n" | ./app shell --data /tmp/bdb
./app bench 50000
./app serve --port 8111 --data /tmp/bdb
```

Example CLI output:

```
id | name | n
1 | ada | 10
2 | bob | 7
(2 rows)
```

Explain output for a primary-key lookup:

```
INDEX POINT LOOKUP table=t uses primary B+tree point seek filters=1 key_len=8 low_len=0 high_len=0
```

Persistence files under `--data DIR`: `snapshot` (header + pages) and `wal.log` (WAL records). Deleting the directory starts a fresh database.

## HTTP API

`GET /` serves the SQL console. `GET /api/health` → `{"ok":true,"service":"blooddb"}`.

`POST /api/exec` — body `{"sql":"..."}`. Success is 200 with `{"ok":true,"kind":"rows|ok|explain","columns":[...],"rows":[[...]],"row_count":n,"affected":n,"message":"...","ms":0}` (SQL select/DDL/DML); bad SQL is 400 with `{"ok":false,"error":"...","code":"...","ms":0}`.

`GET /api/tables` → `[{"name":"items","columns":["id","name","qty"],"rows":2}]`.

`GET /api/tables/{t}/rows?limit=50&offset=0` → array of row objects (limit capped at 1000).

`GET /api/stats` → `{"pages":3,"wal_bytes":20653,"txns":2,"tables":1,"uptime_ms":...}`.

Verified curl transcript (server on port 8111, data `/tmp/bdb_serve`):

```
$ curl -s http://127.0.0.1:8111/api/health
{"ok":true,"service":"blooddb"}

$ curl -s -X POST http://127.0.0.1:8111/api/exec -H 'content-type: application/json' \
    --data '{"sql":"CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT, qty INTEGER)"}'
{"ok":true,"kind":"ok","columns":[],"rows":[],"row_count":0,"affected":0,"message":"table created","ms":0}

$ curl -s -X POST http://127.0.0.1:8111/api/exec -H 'content-type: application/json' \
    --data '{"sql":"INSERT INTO items VALUES (1, '\''bolt'\'', 40), (2, '\''nut'\'', 120)"}'
{"ok":true,"kind":"ok","columns":[],"rows":[],"row_count":0,"affected":2,"message":"rows inserted","ms":0}

$ curl -s -X POST http://127.0.0.1:8111/api/exec -H 'content-type: application/json' \
    --data '{"sql":"SELECT id, name, qty FROM items WHERE qty > 50"}'
{"ok":true,"kind":"rows","columns":["id","name","qty"],"rows":[[2,"nut",120]],"row_count":1,"affected":0,"message":"","ms":0}

$ curl -s -X POST http://127.0.0.1:8111/api/exec -H 'content-type: application/json' \
    --data '{"sql":"EXPLAIN SELECT * FROM items WHERE id = 1"}'
{"ok":true,"kind":"explain","columns":[],"rows":[],"row_count":0,"affected":0,"message":"INDEX POINT LOOKUP table=items uses primary B+tree point seek filters=1 key_len=8 low_len=0 high_len=0","ms":0}

$ curl -s http://127.0.0.1:8111/api/tables
[{"name":"items","columns":["id","name","qty"],"rows":2}]

$ curl -s 'http://127.0.0.1:8111/api/tables/items/rows?limit=5&offset=0'
[{"id":1,"name":"bolt","qty":40},{"id":2,"name":"nut","qty":120}]

$ curl -s http://127.0.0.1:8111/api/stats
{"pages":3,"wal_bytes":20653,"txns":2,"tables":1,"uptime_ms":26094}

$ curl -s -o /tmp/bad.out -w '%{http_code}' -X POST http://127.0.0.1:8111/api/exec \
    -H 'content-type: application/json' --data '{"sql":"SELECT * FROM nope"}'
400
$ cat /tmp/bad.out
{"ok":false,"error":"unknown table nope","code":"unknown_table","ms":0}

$ curl -s http://127.0.0.1:8111/ | head -1
<!doctype html>
```

The sidebar `GET /` response is the dark console HTML with the textarea, examples, tables sidebar and results table (the browser UI calls the same API).

## Architecture

```
CLI main.blood                  server.blood (http.App: App / DataApp)     web_ui.blood (inline HTML/CSS/JS)
  exec/shell/bench/serve          GET /  /api/exec /api/tables /rows /stats /health
        |                                    |
        +----------> sql.blood <-------------+  (lexer -> recursive-descent parser -> planner -> executor)
                        |  plans: PK point / PK range / PK order / full scan
                        v
             db.blood  (catalog, row encoding, snapshot txns, version chains, commit, WAL batching)
              |          |            |
              v          v            v
          btree.blood  engine.blood  wal.blood
          B+tree pages  Pager/pages  CRC32 + WAL records + replay
                        (page 0 header, freelist, 4096-byte pages, dirty set)
```

A statement starts at the CLI or `POST /api/exec`, goes through `sql.blood`, and mutates rows via `db.blood` transactions. Commit applies the buffered writes to the B+tree pages, updates version chains, syncs page 0, and appends Begin + PageImage(s) + Commit records to the WAL buffer. `store_io.blood` maps a data directory to `snapshot` + `wal.log`; on open, `wal_replay_into` applies committed page images over the snapshot, then the catalog tree is reloaded.

Page layout, key/row encoding, WAL rules, snapshot semantics, planner rules, limits and tradeoffs are documented in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Benchmarks

Measured on this host: **AMD EPYC Processor (with IBPB), 8 CPUs, Linux 6.8.0-163-generic, Python 3.14.9**. Command:

```sh
python3 bench/bench.py --runs 3 --lookup-runs 1 --n 50000 --lookup-n 200000
```

Numbers are medians of 3 runs for N=50000; the 200000 lookup-only row is 1 run. `bench/results.json` has raw runs, host info and medians. Workloads use the real engine with 8-byte order-preserving keys and 16-byte values (no SQL parser in the timed loop). `bench/baseline.py` is a same-algorithm Python implementation (4096-byte slotted B+tree pages, splits, leaf-chain scans, same WAL record layout; its CRC32 uses `zlib.crc32` so the Python column is not a Python byte loop). `bench/sqlite_baseline.py` runs the analogous SQL workload in `sqlite3` in-memory (and WAL-mode file recovery for the WAL row).

| workload | Blood ms | Python ms | SQLite ms | speedup vs Python |
|---|---:|---:|---:|---:|
| insert 50000 rows, one txn | 1485.40 | 12924.09 | 89.06 | 8.70x |
| insert 50000 rows, autocommit | 4073.42 | 15929.74 | 98.03 | 3.91x |
| point lookups (50000) | 83.31 | 713.26 | 103.95 | 8.56x |
| range scans (50000 x 100 rows) | 1348.20 | 6693.91 | 3814.33 | 4.97x |
| update 50000 rows, one txn | 1093.86 | 8936.09 | 115.57 | 8.17x |
| WAL replay (whole 50000-row log) | 77.81 | 24.36 | 1.74 | 0.31x (Blood loses) |
| point lookups (200000, lookup-only) | 307.78 | 2767.16 | 381.05 | 8.99x |

Reading the results honestly: Blood beats the same-algorithm Python baseline on inserts, lookups, scans, updates (4–9x) because the page code is native and key comparison/scanning avoid Python object churn. SQLite (mature C) wins single-row/transactional inserts, updates and 50k lookups; Blood is faster on the 100-row range-scan workload (1.35 s vs 3.81 s) and within ~1.3x on 200k lookups. Blood **loses WAL replay** to both: Blood recomputes CRC32 with a table loop, while Python uses `zlib.crc32` (C) and SQLite reads its own compact WAL, so despite the engine being native the CRC implementation is the bottleneck on a 6.4 MB page-image log. Autocommit is ~2.7x slower than one-txn because each of the 50k transactions logs dirty page images (~205 MB total WAL).

## Tests

`blood test` runs the sibling test files:

- `engine_tests.blood` — B+tree 5k shuffled inserts, gets, ordered scan vs reference, delete half, bounds/limit; transaction commit/abort/snapshot/conflict; reopen from snapshot and WAL; torn tail; commit-without-end not replayed.
- `wal.blood` — CRC32 known vector (`123456789` → `0xCBF43926`), WAL encode/scan round trip, torn tail ignore, bad CRC rejected.
- `sql_tests.blood` — CREATE/INSERT/SELECT/WHERE/ORDER/LIMIT/count, column-list insert, UPDATE (including PK re-key), DELETE, ranges, TEXT PK, auto rowid table, EXPLAIN index choice, typed error cases.
- `server_tests.blood` — HTTP console, health, stats, exec round trip, tables/rows endpoints, bad SQL 400, bad JSON 400, unknown route/table 404.

## Roadmap

1. Overflow pages for large values/keys and merge/rebalance on delete.
2. Append-only disk WAL + fsync, atomic snapshot swap, crash-injection tests.
3. Persisted MVCC history + explicit SQL `BEGIN/COMMIT/ROLLBACK`.
4. Secondary indexes, OR/joins/GROUP BY, multi-column PKs, NULL three-valued logic.
5. Optimize WAL CRC (word-at-a-time/SIMD) and only log changed page images at checkpoint; incremental autocommit WAL.
6. Benchmarks with concurrent readers/writers, larger working sets, and a Rust/C ceiling.

## Blood fleet

Part of the [BloodWorks](https://github.com/tarunag10/BloodWorks) Blood fleet — hub README, [catalog](https://github.com/tarunag10/BloodWorks/blob/main/catalog.json) and the generated [verification ledger](https://github.com/tarunag10/BloodWorks/blob/main/docs/FLEET_VERIFICATION.md).

<details>
<summary>All 30 Blood repositories</summary>

- [BloodWorks](https://github.com/tarunag10/BloodWorks) — hub: catalog, ledger, shared packages
- [Blood-AI-Switchboard](https://github.com/tarunag10/Blood-AI-Switchboard)
- [BloodAPI](https://github.com/tarunag10/BloodAPI)
- [BloodAgentOS](https://github.com/tarunag10/BloodAgentOS)
- [BloodBenchmark](https://github.com/tarunag10/BloodBenchmark)
- [BloodBrowser](https://github.com/tarunag10/BloodBrowser)
- [BloodBuild](https://github.com/tarunag10/BloodBuild)
- [BloodCache](https://github.com/tarunag10/BloodCache)
- [BloodCode](https://github.com/tarunag10/BloodCode)
- [BloodContextForge](https://github.com/tarunag10/BloodContextForge)
- [BloodContract](https://github.com/tarunag10/BloodContract)
- [BloodDB](https://github.com/tarunag10/BloodDB)
- [BloodDeploy](https://github.com/tarunag10/BloodDeploy)
- [BloodDocument](https://github.com/tarunag10/BloodDocument)
- [BloodDrive](https://github.com/tarunag10/BloodDrive)
- [BloodEvidence](https://github.com/tarunag10/BloodEvidence)
- [BloodFlow](https://github.com/tarunag10/BloodFlow)
- [BloodGit](https://github.com/tarunag10/BloodGit)
- [BloodInference](https://github.com/tarunag10/BloodInference)
- [BloodLegalLint](https://github.com/tarunag10/BloodLegalLint)
- [BloodObserve](https://github.com/tarunag10/BloodObserve)
- [BloodQueue](https://github.com/tarunag10/BloodQueue)
- [BloodReason](https://github.com/tarunag10/BloodReason)
- [BloodRegulatory](https://github.com/tarunag10/BloodRegulatory)
- [BloodResearch](https://github.com/tarunag10/BloodResearch)
- [BloodStudio](https://github.com/tarunag10/BloodStudio)
- [BloodTerminal](https://github.com/tarunag10/BloodTerminal)
- [BloodTest](https://github.com/tarunag10/BloodTest)
- [BloodTransaction](https://github.com/tarunag10/BloodTransaction)
- [BloodVector](https://github.com/tarunag10/BloodVector)

</details>


## Landing page and Vercel deployment

`site/index.html` is a self-contained static landing page for this project (inline CSS/JS, one
`screenshot.png`, no external fonts or CDNs). `vercel.json` at the repo root points at it.

**Vercel dashboard:** import this repository → Framework Preset **Other** → Root Directory `./` →
Build Command *(leave empty)* → Output Directory `site` → Deploy. The page is served at `/`.

**Vercel CLI:**

```sh
npm i -g vercel
vercel login
vercel --prod
```

**From CI or another agent with a token** (never commit the token):

```sh
VERCEL_TOKEN="$VERCEL_TOKEN" npx vercel --prod --yes
```
