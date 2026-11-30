# Roadmap

The detailed, issue-level backlog lives in [`BACKLOG.md`](BACKLOG.md) (active vs
deferred) and in GitHub issues labelled `area:` / `complexity:`. This file is
the short, top-level view.

## Milestone A — Core monitoring (done)

A single self-hosted service that checks endpoints, stores history, and opens
incidents.

- [x] HTTP(S) checks with timeout, expected status, and interval
- [x] Check history with status code, latency, and error message
- [x] Incident lifecycle with configurable failure threshold and auto-resolve
- [x] Dashboard, REST API (bearer token), background scheduler, and CLI
- [x] Alembic migrations and a pytest suite

## Milestone B — Stellar & Soroban (done)

First-class Stellar checks plus on-chain status publishing.

- [x] Horizon, Soroban RPC, contract, account, and asset check types
- [x] Soroban registry contract (`contracts/primus-registry`) + `publish-status`
- [x] See [`docs/stellar.md`](docs/stellar.md)

## Milestone C — Deeper Stellar checks (next)

- [ ] Monitor ledger close time and consensus health ([#199](https://github.com/Optimus-Primex/Primus/issues/199))
- [ ] SEP-10 authentication endpoint monitoring ([#200](https://github.com/Optimus-Primex/Primus/issues/200))
- [ ] SEP-41 / SAC token balance checks ([#196](https://github.com/Optimus-Primex/Primus/issues/196))
- [ ] Filter Soroban contract events by topic ([#201](https://github.com/Optimus-Primex/Primus/issues/201))
- [ ] Soroban contract state check via `getContractData` ([#195](https://github.com/Optimus-Primex/Primus/issues/195))

## Milestone D — Alerting & reliability

- [ ] Pluggable alerting subsystem ([#1](https://github.com/Optimus-Primex/Primus/issues/1))
- [ ] Registry publish retries/backoff ([#202](https://github.com/Optimus-Primex/Primus/issues/202))
- [ ] Verify models and migrations on PostgreSQL ([#167](https://github.com/Optimus-Primex/Primus/issues/167))
- [ ] Retention/pruning of check results ([#25](https://github.com/Optimus-Primex/Primus/issues/25))

## Milestone E — Security hardening

- [ ] Rate limiting for login/registration and the API ([#59](https://github.com/Optimus-Primex/Primus/issues/59), [#82](https://github.com/Optimus-Primex/Primus/issues/82))
- [ ] Harden the SSRF guard with DNS pinning ([#67](https://github.com/Optimus-Primex/Primus/issues/67))
- [ ] Encrypt secret columns with an application key ([#189](https://github.com/Optimus-Primex/Primus/issues/189))
- [ ] Automated tests for security headers ([#72](https://github.com/Optimus-Primex/Primus/issues/72))

## Milestone F — Observability & distribution

- [ ] Request IDs and structured JSON logging ([#78](https://github.com/Optimus-Primex/Primus/issues/78), [#79](https://github.com/Optimus-Primex/Primus/issues/79))
- [ ] Prometheus `/metrics` endpoint ([#80](https://github.com/Optimus-Primex/Primus/issues/80))
- [ ] OpenAPI specification and generated docs ([#73](https://github.com/Optimus-Primex/Primus/issues/73))
- [ ] Optimised multi-stage Docker image ([#97](https://github.com/Optimus-Primex/Primus/issues/97))

## Non-goals (for now)

- A hosted/managed monitoring service.
- Multi-region probe fleets and browser-based synthetic monitoring (tracked as
  future epics in `BACKLOG.md`).

## How to get involved

1. Read [`CONTRIBUTING.md`](CONTRIBUTING.md).
2. Browse issues labelled [`good first issue`](https://github.com/Optimus-Primex/Primus/labels/good%20first%20issue) or `Stellar Wave`.
3. Comment on the issue you want and wait to be assigned before opening a PR.
