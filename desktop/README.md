# BloodDB native desktop app

A small native Blood UI over the BloodDB domain kernel. It filters supplied in-memory rows by exact value match and rejects duplicate or blank IDs; it talks to no database server and makes no network requests.

## Features

- Header and short description.
- Editable JSON input field (pre-filled with a built-in 2-row example).
- **Analyze** — validates the input and fills the summary panel; shows the domain error string (`item limit`, `invalid or duplicate row`, `value too long`) on rejected input, `Invalid JSON` on malformed input, and `Input exceeds 1 MiB` on oversized input.
- **Load sample** — restores the built-in sample JSON and sets status to `Sample loaded`.
- **Clear** — empties the input and resets the summary.
- Summary panel lines: matches, total rows, match IDs, unique values, unmatched rows, duplicate ID status and a status line.

## Kernel parity

`kernel.blood` is a namespace-renamed snapshot of the repository's `workflow.blood` up to `pub fn bench_workflow`. CI checks exact parity, so domain changes in the root must be mirrored here.

## Commands

```bash
blood pkg lock
blood check
blood lint
blood test
blood test --engine native
blood build db_desktop.main -o desktop-app
blood bench
```

## Limitations

Exploratory headless-tested UI prototype; no persistence, no networking, no GPU benchmark. Native host prerequisites: https://github.com/anomalyco/blood/tree/v0.0.28/pkg/ui.
