# Independent QA gates

These tests use tracked source from the **exact HEAD** of the candidate repository (via `git archive`), an ephemeral PostgreSQL cluster on a random loopback port, and a disposable file store. No real `.env`, secrets, files or production connections are used. The cluster and storage are removed in a `finally` block. To test a release candidate after merging all branches, point `--repo` at its clean, committed checkout.

Requirements: candidate's Python virtual environment with its declared runtime packages, PostgreSQL binaries (`initdb`, `pg_ctl`, etc.), `git` and `tar`. Optional real browser E2E additionally requires Node.js 22+ and Chrome/Chromium, using a fresh headless profile. No additional Python test libraries needed.

macOS example from the test checkout:

```sh
/path/to/venv/bin/python tests/acceptance/smoke.py --repo /path/to/candidate \
  --pg-bin /Applications/Postgres.app/Contents/Versions/latest/bin \
  --chrome '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
```

Run without `--chrome` for API/migration tests only. This does **not** substitute for the release browser gate. All share tests create synthetic local-only HTTP URLs; never publish them.

A release may proceed only with a passing exact integrated SHA; production backup/deployment and target architecture/runtime gates remain separate. Existing historical baseline `4315063` failed concrete input and error-handling assertions, so the baseline is not an acceptance candidate.
