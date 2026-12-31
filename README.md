# BloodDB

Status: **complete v1.0.0**. Native Blood JSON CLI and desktop app that filter supplied in-memory rows by exact key/value match and reject duplicate IDs. It runs no database server, performs no network access and persists nothing.

Part of [BloodWorks](https://github.com/tarunag10/BloodWorks). Toolchain: Blood `0.0.28` and Clang.

## What it does

Given a request `{ "value": <target>, "items": [ { "id": <str>, "value": <str> }, ... ] }`, BloodDB validates the rows and returns which row IDs carry the exact target value, in input order, plus summary counters:

- `matches` / `match_ids` — IDs of rows whose `value` equals the target, in input order.
- `first_match_id` — the first matching ID, or `""` when nothing matches.
- `total_rows` — number of supplied rows.
- `unmatched_count` — rows whose value did not match (`total_rows - matches.len()`).
- `unique_value_count` — number of distinct `value` strings across all rows.
- `duplicate_free` — `true` for any valid request (duplicate IDs are rejected before a response is built); `false` on rejection responses.
- `ok` / `error` — `true` with `""`, or `false` with a stable error string.

## JSON contract

Input (`examples/valid.json`):

```json
{"value":"blue","items":[{"id":"r1","value":"blue"},{"id":"r2","value":"red"},{"id":"r3","value":"blue"}]}
```

Output:

```json
{"ok":true,"error":"","matches":["r1","r3"],"total_rows":3,"match_ids":["r1","r3"],"first_match_id":"r1","unmatched_count":1,"duplicate_free":true,"unique_value_count":2}
```

Rejected input (`examples/invalid.json`, duplicate `r1`) still exits `0` and returns a domain error with zeroed counters:

```json
{"ok":false,"error":"invalid or duplicate row","matches":[],"total_rows":0,"match_ids":[],"first_match_id":"","unmatched_count":0,"duplicate_free":false,"unique_value_count":0}
```

Malformed JSON (or JSON that is not a valid `Request`) exits `2` on the CLI and shows `Invalid JSON` in the desktop app.

## Limits and errors

| Condition | Result |
| --- | --- |
| More than 4096 items | `ok:false`, `error:"item limit"` |
| Blank (empty/whitespace) ID or duplicate ID | `ok:false`, `error:"invalid or duplicate row"` |
| Target `value` or any item `value` longer than 1024 bytes | `ok:false`, `error:"value too long"` |
| Malformed / non-Request JSON | CLI exit `2`; desktop `Invalid JSON` |
| Desktop input over 1 MiB | Desktop status `Input exceeds 1 MiB` |
| Stdin I/O failure or stdin over 1 MiB (CLI) | CLI exit `1` |

Value comparison is exact and byte-based (case-sensitive, no trimming or Unicode normalization). IDs are rejected when blank after trimming, but are otherwise compared verbatim.

## Commands

```sh
blood pkg lock
blood check
blood lint
blood test
blood test --engine native
blood build blood_db.main -o app
python3 tests/integration.py
blood bench
python3 evals/run.py
```

## Desktop app

`desktop/` is a separate Blood package (`db_desktop`) wrapping a parity-checked snapshot of the domain in `desktop/kernel.blood`. It provides a header, description, editable input field, **Analyze / Load sample / Clear** buttons and a summary panel listing matches, total rows, match IDs, unique values, unmatched rows, duplicate status and a status line. See `desktop/README.md`.

## Architecture

`workflow.blood` holds pure, capability-free domain code (`Item`, `Request`, `Response`, `plan`, `process_json`, benchmarks). `main.blood` is the CLI: stdin JSON to stdout JSON with exit codes `0` / `1` / `2`. `evals/` is a held-out evaluation harness. `tests/cases.json` holds golden fixtures exercised end-to-end by `tests/integration.py`. Details in `docs/ARCHITECTURE.md`.

## Evaluation

`evals/` runs 17 held-out cases against `process_json` through a native binary and scores field-by-field equality of the full `Response`. It prints `{total, passed, failed, pass_rate_bps, failed_ids}` and exits `0` only when `pass_rate_bps >= 9000`. See `evals/README.md`.

## Benchmarks

`blood bench` runs `bench_workflow` (decode + plan + encode a 2-row payload) and `bench_plan_many` (same for a 32-row payload). These measure the CLI action only, not UI rendering.

## Honest limitations

- In-memory only: each invocation processes one supplied request; there is no storage, indexing or server mode.
- Matching is exact string equality only — no regex, ranges, ordering, projection or pagination.
- Fixed caps: 4096 items, 1024-byte values, 1 MiB desktop input.
- `duplicate_free` is informational: a valid response always reports `true` because duplicates are rejected with an error response.
- The desktop UI is an exploratory headless-tested prototype; its benchmark does not measure GPU rendering.
- No Unicode normalization; values are compared as supplied.

## License

MIT — see `LICENSE`.
