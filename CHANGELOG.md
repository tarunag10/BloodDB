# Changelog

## v1.0.0 (2026-12-31)

- Toolchain pinned to Blood `0.0.28` (root + desktop packages, CI workflows and SHA-256).
- Domain completion in `workflow.blood`: added `total_rows`, `match_ids`, `first_match_id`, `unmatched_count`, `duplicate_free` and `unique_value_count` to `Response`; existing fields (`ok`, `error`, `matches`) keep their meaning.
- Validation: item cap 4096 (`item limit`), unique non-blank IDs (`invalid or duplicate row`), target and item value length cap 1024 (`value too long`), overflow-safe counters.
- `workflow_tests.blood`: 16 tests covering matches, no matches, many matches, empty items, 4096/4097 boundaries, duplicate/blank IDs, long values and the 1024 boundary, `first_match_id`, `match_ids` order, case sensitivity, `unique_value_count` and determinism.
- Desktop app: header, description, editable input, Analyze / Load sample / Clear buttons, summary panel (matches, total rows, match IDs, unique values, unmatched rows, duplicate status, status line); 8 UI tests.
- Evaluation harness in `evals/`: 17 held-out cases, scorer helpers, native eval binary, Python runner, 5 scorer tests.
- Benchmarks: added `bench_plan_many` alongside `bench_workflow`.
- Integration fixtures expanded to 11 cases; docs (`README.md`, `CONTRIBUTING.md`, `docs/ARCHITECTURE.md`), examples, `LICENSE`.

## v0.1.0

- Initial experimental BloodDB CLI: `Item`/`Request`/`Response`, `plan`, `process_json`, duplicate-ID rejection and three integration fixtures.
