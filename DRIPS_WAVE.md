# Drips Wave submission readiness

## Repository

- **Repository:** `Optimus-Primex/Primus`
- **Default branch:** `main`
- **License:** MIT
- **Program:** Stellar Wave (Drips)

## What this project is (scope)

Primus is a **self-hosted uptime and endpoint monitor**. It periodically checks
the endpoints you care about — HTTP(S) services as well as **Stellar Horizon**
and **Soroban RPC** nodes, contracts, accounts, and assets — records the result,
tracks uptime and latency, and opens an **incident** when an endpoint starts
failing. It ships a web dashboard, a token-authenticated REST API, a background
scheduler, a CLI, database migrations, a pytest suite, and CI.

The whole application is a single, readable Python/Flask codebase plus one
Soroban registry contract, so it can be audited and self-hosted without a
third-party SaaS.

### In scope for a Wave

- Monitoring check types: HTTP assertions, TLS/DNS/TCP/ICMP, multi-step checks,
  and deeper Stellar/Soroban checks (SEP-10, SAC balances, contract state).
- Incident lifecycle and alerting: notification channels, escalation,
  maintenance windows, anti-flapping.
- Reliability: scheduler leadership, retries/backoff, retention/pruning,
  PostgreSQL parity.
- Security: rate limiting, password reset, SSRF hardening, secret encryption.
- API, dashboards, documentation, and CI that are genuinely Wave-sized.

### Out of scope (non-goals)

- A hosted/managed monitoring service.
- Distributed browser-based synthetic monitoring (tracked, not in the active set).
- Multi-region probe fleets (tracked as a future epic).

## Maintenance evidence

- **CI** (`.github/workflows/ci.yml`): Python 3.11/3.12 matrix with `ruff`
  lint + format, `pytest` with coverage, a migration-apply check, a security job
  (`pip-audit`, `bandit`), a Docker build, and a Soroban contract
  `cargo test` + wasm build.
- **Security** (`.github/workflows/security.yml`): secret scan, dependency
  review on PRs, and CodeQL for Python.
- **Community files:** `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md`,
  issue templates, pull request template, `CODEOWNERS`, Dependabot, and
  `.editorconfig`.
- **Documentation:** `docs/architecture.md`, `docs/api.md`, `docs/stellar.md`,
  `docs/security-review.md`, `docs/performance-review.md`.
- **Living backlog:** `BACKLOG.md` (active vs deferred) backed by GitHub issues
  labelled `area:` and `complexity:`.

## Wave issue plan

The backlog is deliberately small and grouped. Issues carry `area:` labels
(`monitoring`, `alerting`, `reliability`, `security`, `observability`, `api`,
`ui`, `testing`, `infrastructure`), `complexity:` labels (`easy`, `medium`,
`hard`), and a curated set of `good first issue` entry points such as:

- [#201](https://github.com/Optimus-Primex/Primus/issues/201) — filter Soroban contract events by topic (`good first issue`)
- [#203](https://github.com/Optimus-Primex/Primus/issues/203) — validate Stellar strkeys with checksum verification (`good first issue`)
- [#72](https://github.com/Optimus-Primex/Primus/issues/72) — automated tests for security headers (`good first issue`)
- [#91](https://github.com/Optimus-Primex/Primus/issues/91) — coverage gate in CI

Near-term, high-signal work: [#199](https://github.com/Optimus-Primex/Primus/issues/199)
(ledger close-time health), [#200](https://github.com/Optimus-Primex/Primus/issues/200)
(SEP-10 monitoring), [#202](https://github.com/Optimus-Primex/Primus/issues/202)
(registry publish retries), and [#167](https://github.com/Optimus-Primex/Primus/issues/167)
(PostgreSQL verification).

Assignment is required before starting; one issue per pull request.

## Before submitting

- Link this file in the Drips Wave application.
- Keep CI green on `main` and keep `BACKLOG.md` in sync with the issue tracker.
- Keep the `good first issue` set accurate; close or relabel anything already
  implemented.
