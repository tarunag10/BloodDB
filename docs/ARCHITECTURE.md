# BloodDB Architecture

## Module map

| file | role | effects |
|---|---|---|
| `engine.blood` | constants, `DbError`, byte helpers, `Pager` (pages, header, freelist, snapshot, page-image apply) | pure |
| `btree.blood` | slotted 4096-byte leaf/internal pages, encoding/decoding, search, split insert, tombstone delete, range scan | pure |
| `wal.blood` | CRC32 table, WAL record encode/scan, replay into a `Pager` | pure |
| `db.blood` | catalog B+tree, `Value`/row/key encoding, `Db`, transactions, version chains, commit, dirty-page WAL logging | pure |
| `sql.blood` | lexer, recursive-descent parser, planner, executor, `sql_exec`/`sql_try` | pure |
| `json_util.blood` | JSON string escaping and result/row/table JSON encoding | pure |
| `store_io.blood` | data dir → snapshot/wal files, load/save | `std.sys.Fs`, `Stdio` |
| `main.blood` | CLI: exec, shell, bench, serve, help | `std.sys.Host` |
| `server.blood` | routes, handlers, `App` (in-memory) and `DataApp` (disk-backed), `serve_http` | `http.App`, `Fs` |
| `web_ui.blood` | inline dark SQL console HTML/CSS/JS string | pure |
| `bench.blood` | benchmark workloads, prints one JSON line | Host clock |
| `bench/baseline.py` | same-algorithm Python engine (B+tree pages + WAL) | none |
| `bench/sqlite_baseline.py` | sqlite3 analog workloads | none |
| `bench/bench.py` | runs all three, medians, markdown table, results.json | none |

## Pager and pages

Page size is 4096 bytes. Page 0 is the file header; page id `i` is `pager.pages[i]`. `Pager` keeps a `Vec<[u8; 4096]>` page cache plus header fields (`freelist_head`, `catalog_root`, `meta_root`, `commit_seq`, `next_lsn`) and a `dirty` list of page ids touched since the last WAL flush.

Header page 0 layout (little-endian):

| offset | size | field |
|---:|---:|---|
| 0 | 4 | magic `0x42444C42` ("BLDB" little-endian) |
| 4 | 4 | version `1` |
| 8 | 4 | page size `4096` |
| 12 | 4 | page count |
| 16 | 4 | freelist head (0 = empty) |
| 20 | 4 | catalog root page id |
| 24 | 4 | meta root (reserved) |
| 28 | 8 | commit sequence |
| 36 | 8 | next WAL LSN |

`Pager.alloc` pops the freelist head (its first 4 bytes are the next free id) or appends a zero page; `free` writes the next link and pushes onto the freelist. A freed page's kind is 0. `to_snapshot` syncs the header and concatenates all pages; `from_snapshot` validates magic/version/page size/count and loads pages. `apply_page_image` replaces one page (or page 0 header fields) and extends the page vector if needed.

### B+tree page layouts

Common 16-byte header:

| offset | size | field |
|---:|---:|---|
| 0 | 1 | kind: 0 free, 1 leaf, 2 internal |
| 1 | 2 | entry count (leaf entries or internal separators) |
| 3 | 2 | data offset (lowest byte used by packed key/value data) |
| 8 | 4 | leaf: next leaf page id (0 = end); internal: child0 page id |
| 16 | … | slots, 8 bytes each |

Slots grow upward from offset 16; key/value bytes are packed downward from offset 4096; free space is between `16 + 8*n` and `data_offset`.

- Leaf slot: `key_off u16`, `key_len u16`, `val_off u16`, `val_len u16`.
- Internal slot: `key_off u16`, `key_len u16`, `child u32` (right child for that separator). Internal pages have `n+1` children: `child0` in the header, then `child` of each slot; separators are ascending and separator `i` is the minimum key of the subtree to its right.

Insertion descends by routing on internal separators (`upper_bound` count of separators ≤ key: index 0 → `child0`, else slot `index-1`'s child). A leaf insert decodes entries, replaces or inserts sorted, and rebuilds the page; if it exceeds 4096 bytes it splits at `n/2`: old page keeps the left half, a new page gets the right half, leaf next pointers are linked left→right, and the minimum key of the right page is promoted. Internal insert adds the separator/right child; overflow promotes the middle separator and splits separators around it (right child0 = promoted entry's child). Root split allocates a new internal root with `child0 = old root` and one separator → new right.

Deletion finds the leaf, binary-searches the key, removes it, and re-encodes the page with its sibling pointer unchanged. Pages are not merged; an empty leaf remains in the chain. Range scan seeks the leaf for the low bound, applies the low inclusive/exclusive rule inside the leaf, then walks leaf next pointers until the high bound or limit. Search and routing compare keys directly on page bytes (no decode of all entries).

Limits: key ≤ 512 B, value ≤ 3000 B (leaves fit one max entry: `16 + 8 + 512 + 3000 = 3536`). `btree_put` fails with typed `key_too_large` / `value_too_large`.

## WAL and recovery

Record envelope: `[u32 len][u32 crc32][u64 lsn][u8 kind][payload]`, all little-endian. `len` is the body length (`8 + 1 + payload.len()`). CRC32 is IEEE (reflected polynomial `0xEDB88320`, initial/final XOR `0xFFFFFFFF`) over the body bytes (LSN + kind + payload), computed with a 256-entry table built once in a const.

Kinds: `1 Begin`, `2 Commit`, `3 PageImage` (payload `u32 page_id` + 4096-byte page image), `4 Abort`. A commit's records are contiguous: Begin, the deduplicated dirty-page images plus the header page image, Commit. `db_log_dirty` computes the record count first, advances `next_lsn`, syncs page 0 (so the logged header carries the final LSN/page count), then encodes the records into the in-memory WAL buffer and clears the dirty set.

`wal_scan` walks records until EOF; a short next header, truncated body, `len < 9`, or CRC mismatch stops the scan and reports the remaining bytes as `torn_bytes` (the torn tail is ignored, earlier records kept). `wal_replay_into` tracks one contiguous transaction at a time: Begin starts pending images, PageImage buffers `(id, image)`, Commit applies all pending images to the `Pager` and increments commit/image counters, Abort discards, and a transaction with no Commit at EOF is not applied. `db_open(snapshot, wal)` loads the snapshot, replays the WAL, grows the page vector to the header page count if needed, and reloads the catalog tables from the catalog tree.

## Catalog, keys, and row encoding

The catalog is a B+tree at `pager.catalog_root`. Catalog key = table name bytes; catalog value:

`u32 root`, `u64 next_rowid`, `u8 key_kind` (0 auto rowid, 1 INTEGER PK, 2 TEXT PK), `u16 ncols`, then per column: `u16 name_len`, name bytes, `u8 type` (0 INTEGER, 1 TEXT), `u8 pk_flag`.

On commit, touched tables whose root page or `next_rowid` changed get their catalog entry rewritten in the same transaction (so the commit's page images include the catalog change and replay keeps root metadata consistent). Tables are also kept in `Db.tables` for execution; the catalog is reloaded from pages on open.

Keys: INTEGER PK uses order-preserving big-endian `(v.to_u64() ^ 0x8000000000000000)`; auto rowid uses big-endian u64; TEXT PK uses raw UTF-8 bytes. Row value: for each column, tag `0` NULL, `1` + 8-byte little-endian i64, `2` + u32 length + UTF-8 bytes. `encode_row`/`decode_row` validate lengths and return `corrupt` on truncation.

## Transactions and snapshot isolation

`Db` holds `commit_seq`, a global `next_txn`, and a map `txn_id -> Txn { snapshot, writes: Vec<WriteOp { table, key, Option<value> }> }`. `begin()` records `snapshot = commit_seq`. `txn_put`/`txn_delete` validate bounds/table and append to the write set. `txn_get` checks the txn's own writes from newest to oldest (read-your-writes), then: if `snapshot == commit_seq`, reads the B+tree directly (fast path); otherwise reads the table's per-key version chain for the newest version with `seq <= snapshot` (deleted versions are `None`).

Each table has `versions: Map<Vec<u8>, Vec<Version { seq, deleted, value }>>`. On commit:

1. **Conflict pass** — for every written key whose chain has a top version with `seq > txn.snapshot`, fail `conflict` (write-write conflict between snapshot and commit). The transaction is consumed/aborted on failure.
2. **Apply pass** — for each write, ensure a baseline version exists at seq 0 (the previous B+tree value, or deleted if absent), append the new version at `newseq = commit_seq + 1`, apply the B+tree put/delete, update the table root, and sync catalog metadata if root/next_rowid changed.
3. Set `commit_seq`, bump `commits`, `db_log_dirty` (WAL).

This is snapshot isolation with first-committer-wins write-write conflicts; it is not serializable (read-only snapshot reads are consistent at the snapshot, write skew is possible). Version chains are in memory only; after reopen chains start empty and the next write snapshots the current B+tree value as baseline seq 0.

## SQL layer

**Lexer** (`sql_tokenize`): identifiers (`[A-Za-z_$][A-Za-z0-9_$]*`), unsigned integer literals, `'...'` strings with `''` escaping, symbols and two-char operators (`<=`, `>=`, `!=`, `<>`), `--` line comments, whitespace. Keywords are matched case-insensitively; identifiers are exact.

**Parser**: recursive descent returning `ParsedStmt { explain, stmt }`. Statements: `CREATE TABLE name (col TYPE [PRIMARY KEY], ...)`, `INSERT INTO t [(cols)] VALUES (...), (...)`, `SELECT (* | col,... | count(*)) FROM t [WHERE ...] [ORDER BY col [ASC|DESC]] [LIMIT n]`, `UPDATE t SET col = lit,... [WHERE ...]`, `DELETE FROM t [WHERE ...]`, optional `EXPLAIN` prefix, `;` separators.

**Planner** (`build_plan`): for a single table, scan `WHERE` predicates on the primary-key column (when the table has a declared PK): first equality → `PLAN_POINT` (encode literal as key); first `>`/`>=` and `<`/`<=` → `PLAN_RANGE` with low/high bounds and inclusivity; `ORDER BY pk` on an otherwise full scan → `PLAN_ORDER` (ordered B+tree scan, reversed for DESC). Otherwise `PLAN_FULL`. Residual predicates are always evaluated on decoded rows, so loose bounds remain correct. `EXPLAIN` returns a text plan (`INDEX POINT LOOKUP ...`, `INDEX RANGE SCAN ...`, `INDEX ORDER SCAN ...`, `FULL SCAN ...`).

**Executor**: validates columns and literal types against schema (`unknown_column`, `type_mismatch`); compiles predicates to `(col index, op, Value)`; scans via point get, bounded range scan, or full ordered scan; filters with AND; sorts non-PK `ORDER BY` in memory (`sort_by` comparator, then reverse for DESC); projects columns; applies `LIMIT`; `count(*)` returns one `count` row. INSERT validates all rows first (column list mapping, missing columns → NULL, PK non-null/type, duplicate key against latest state and within the batch, row size), then runs one engine transaction. UPDATE/DELETE scan matching rows and run one transaction; UPDATE on a declared PK that changes re-keys (delete old, put new, duplicate check); auto-rowid tables keep the internal key. All SQL failures are typed `DbError`; `sql_try` captures them into `SqlOutcome` for CLI/HTTP.

## HTTP + UI

`server.blood` registers six routes in order (route ids 0–5): `/`, `/api/health`, `/api/tables`, `POST /api/exec`, `/api/tables/{table}/rows`, `/api/stats`. State is `std.sync.Shared<std.sync.Mutex<SrvState { db, start_ns, data_dir, persist }>>`. `App` is the in-memory layer for tests (`Db.new()`, no persistence). `DataApp(dir)` loads `snapshot`+`wal.log` at construction and, after a 200 on route 3, saves snapshot + wal while holding the mutex. Responses are built with manual JSON builders (`json_util.blood`) to keep dynamic/mixed-type SQL rows exact; status 400 on bad JSON/SQL, 404 on unknown table/route. Row listing decodes values and emits objects keyed by column names, applying `limit`/`offset` after a B+tree scan.

`web_ui.blood` is one raw string constant: dark theme, sidebar table list (click → `SELECT * FROM t LIMIT 50`), example query buttons, textarea with Ctrl+Enter, results table built with `textContent` (no innerHTML injection), status line with rows and server `ms`. No external assets.

## Persistence

`store_io.blood` defines `<dir>/snapshot` and `<dir>/wal.log`. Loading reads both (missing files → empty bytes) and calls `db_open`. Saving calls `db_snapshot` (sync header + serialize all pages) and writes snapshot and the WAL buffer with `std.sys.Fs.write`. Writes are not fsynced or atomically renamed; the torn-tail rule in `wal_scan` and the snapshot header validation handle truncated files. `exec` and `shell` save after SQL runs; `serve` saves after each successful `/api/exec`.

## Performance notes and honest losses

- Native B+tree pages + direct byte comparison make lookups/scans/updates 4–9x faster than the Python baseline.
- Per-insert work decodes/re-encodes a leaf page (~120 entries max at 24 B/entry), which is why one-txn inserts are ~30 µs/row; autocommit additionally logs a 4 KB page image per txn (~205 MB WAL for 50k rows), costing ~80 µs/commit.
- WAL replay is CRC-bound: Blood's table-driven byte loop recomputes CRC32 over every page image; Python's `zlib.crc32` is C and SQLite's WAL is compact, so Blood loses that row in the benchmark.
- `Db` transactions store table name strings per write and clone keys into version chains; a table-id-keyed write op would cut overhead further.
