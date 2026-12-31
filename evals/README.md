# Evals

Held-out evaluation harness for BloodDB.

## Methodology

- **Golden cases**: `evals/cases.json` contains 17 held-out cases, each with an `id`, a raw JSON `input` string (fed to `process_json`) and the exact `expected` `Response` object. Cases cover single and multiple matches, no matches, empty items, empty target values, Unicode values and IDs, duplicate/blank/whitespace IDs, long item and target values (1025 bytes) and the 1024-byte boundary, the 4096-item capacity boundary and its 4097 rejection, match ordering, case sensitivity and distinct-value counting.
- **Invariants checked per case**: the full `Response` is compared field-by-field (`responses_equal`): `ok`, `error`, `total_rows`, `first_match_id`, `unmatched_count`, `duplicate_free`, `unique_value_count`, and every element of `matches` and `match_ids` in order. Any decode failure is a failed case (sentinel error `"__decode_failed__"` never matches an expected case).
- **Score**: `pass_rate_bps = round(passed * 10000 / total)` in basis points (0 = 0). `failed_ids` lists the ids of failing cases.
- **Threshold**: the eval binary exits `0` only when `pass_rate_bps >= 9000` (90% pass rate); otherwise `1`. `evals/run.py` additionally asserts the threshold and that `passed + failed == total`.

## Files

- `eval.blood`: `namespace blood_db` — `EvalCase`, `EvalReport`, scorer helpers (`score_bps`, `threshold_ok`, `responses_equal`) and `pub fn eval_main() -> u8`. Also defines `namespace blood_db.eval_app` with `pub fn main()` because Blood requires a binary entry that uses capabilities to be named `main`.
- `eval_tests.blood`: unit tests for the scorer helpers (`blood test` picks them up).
- `cases.json`: held-out golden cases.
- `run.py`: builds the binary and runs it on `cases.json`.

## Commands

```bash
blood test                       # includes evals/eval_tests.blood
blood build blood_db.eval_app.main -o evals/eval_app
./evals/eval_app evals/cases.json
python3 evals/run.py             # builds, runs, asserts pass_rate_bps >= 9000
```
