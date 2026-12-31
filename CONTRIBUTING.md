# Contributing to BloodDB

Thanks for helping improve BloodDB.

## Setup

- Install Blood `0.0.28` (`anomalyco/blood` release `v0.0.28`) and a C compiler (`clang`).
- Run `blood pkg lock` in the repository root and in `desktop/` to fetch dependencies.

## Local checks

Run these before every commit (CI runs the same set):

```bash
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

Desktop changes additionally require, from `desktop/`:

```bash
blood pkg lock
blood check
blood lint
blood test
blood test --engine native
```

## Rules

- `blood lint` must report 0 findings; `blood check` must pass.
- Keep the JSON contract backward compatible: existing fields (`ok`, `error`, `matches`) keep their meaning. New fields are additive.
- Avoid floating point; keep counters overflow-safe (bounded by the 4096-item cap).
- Keep `process_json(text: str) -> str fails { std.json.Bad }` signature unchanged.
- If you change `workflow.blood`, regenerate `desktop/kernel.blood` as the namespace-renamed prefix up to `pub fn bench_workflow` (CI verifies exact parity).
- Add or update tests in `workflow_tests.blood`, `desktop/desktop_tests.blood` and `evals/eval_tests.blood`, plus golden cases in `tests/cases.json` / `evals/cases.json` when behavior changes.
- Update `README.md` and `CHANGELOG.md` for user-facing changes.

## Commit style

Short imperative subject lines, e.g. `Add first_match_id to Response`.
