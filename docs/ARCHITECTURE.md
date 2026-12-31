# BloodDB architecture

## Layers

1. **Domain (`workflow.blood`)** — pure, capability-free functions and records.
   - `Item { id: str, value: str }`, `Request { value: str, items: Vec<Item> }`, `Response { ok, error, matches, total_rows, match_ids, first_match_id, unmatched_count, duplicate_free, unique_value_count }` all with `@derive(std.Json)` so decode/encode are generated.
   - `plan(req: Request) -> Response`: validates in one pass — item cap via `bloodworks.fits(items.len(), 0, MAX_ITEMS)`, target value length, then per row: blank/duplicate ID (`seen.contains`), item value length, distinct-value tracking (`values.contains`), and match accumulation when `e.value == req.value`. After the pass it fills `first_match_id` from the first match and `unmatched_count = total - matched`.
   - `process_json(text) -> str fails { std.json.Bad }`: decodes `Request`, plans, encodes `Response`.
   - Constants: `MAX_ITEMS = 4096`, `MAX_VALUE_LEN = 1024`, `MAX_INPUT_BYTES = 1048576`.
   - Error responses are built by `bad(message)` with zeroed counters, `duplicate_free: false` and empty lists, preserving the original error strings (`item limit`, `invalid or duplicate row`) and adding `value too long`.
2. **CLI (`main.blood`)** — reads stdin up to 1 MiB, calls `process_json`, writes JSON to stdout. Exit codes: `0` success (including `ok:false` domain errors), `1` `std.sys.IoError`, `2` `std.Malformed` / `std.json.Bad`.
3. **Desktop (`desktop/`)** — separate Blood package `db_desktop` depending on `ui` (FFI allowance) and `bloodworks`.
   - `kernel.blood` is an exact namespace-renamed snapshot of the domain prefix (everything before `pub fn bench_workflow`), verified by the desktop CI workflow.
   - `main.blood`: `Msg { Edit(str), Analyze, LoadSample, Clear }`, `State` with input, status and six summary lines, `analyze_summary(input)` returning a `Summary`, and `draw`/`on` for the `ui.Scene`/`ui.View` API. Status shows `Ready`, `Analysis complete: N matches`, `Invalid JSON`, `Input exceeds 1 MiB`, `Sample loaded`, or the domain error string. `bench_desktop_action` benchmarks `analyze`.
4. **Evaluation (`evals/`)** — `eval.blood` declares `namespace blood_db` with `EvalCase`, `EvalReport`, `score_bps`, `threshold_ok`, `responses_equal`, `eval_main`, plus `namespace blood_db.eval_app { pub fn main() }` as the binary entry wrapper (Blood requires entries with `needs` to be `main`). `run.py` builds and asserts `pass_rate_bps >= 9000`.
5. **Fixtures (`tests/`)** — `cases.json` golden inputs/expected outputs exercised through the compiled `app` binary by `integration.py` (exact JSON equality), plus malformed inputs that must exit `2`.

## Semantics

- `matches` and `match_ids` are identical lists of matching IDs in input order; `matches` is kept for backward compatibility.
- `total_rows` = number of supplied items; `unmatched_count = total_rows - matches.len()`; `unique_value_count` = distinct `value` strings across rows.
- `duplicate_free` is `true` on every valid response (duplicate IDs abort the plan) and `false` on error responses.
- Validation is one pass; the first failing row decides the error, so an error response never carries partial counters.
- String comparison is exact byte equality (case-sensitive, no trimming); IDs are checked for blankness using `trim()` but matched verbatim.

## Benchmarks

`bench_workflow` exercises JSON decode/encode on a two-row payload; `bench_plan_many` runs decode/plan/encode on a 32-row payload. Both mix `black_box(result.len())` into the accumulator.

## Dependencies

`bloodworks` core (Git, pinned rev) supplies `bloodworks.fits`. The desktop package additionally uses the sibling `ui` package with `allow_ffi: true` and the `blood_ui_live_relayout_cb` callback allowance.
