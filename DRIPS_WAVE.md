# Drips Wave submission readiness — Primus

Primus is a self-hosted uptime and Stellar/Soroban endpoint monitor: a Flask web
UI, REST API, scheduler, CLI and Soroban registry contract in one auditable
Python codebase.

**Readiness in one line:** ready to submit. The repository meets the public-repo
checklist, ships a working end-to-end stack with CI, and has a curated set of
unassigned `Stellar Wave` issues sized for Wave contributors.

## Why this fits the Drip / Stellar Wave maintainer program

- **Real, runnable product.** Not a scaffold — it starts, monitors, and can write
  results on-chain through the included Soroban contract.
- **Clear contributor on-ramp.** `good first issue`s are small, self-contained,
  and each carries acceptance criteria and a verification command.
- **Low reviewer load.** Small PR surface, conventional commits, and a test suite
  that runs locally and in CI.

## What is already in place

- README, LICENSE, SECURITY, CODE_OF_CONDUCT, CONTRIBUTING, ROADMAP, CHANGELOG,
  CODEOWNERS, `.editorconfig`, `.gitignore`, Dependabot, CI/security workflows.
- Bug/feature issue templates and a PR template.
- `good first issue`, `help wanted`, `complexity:` and `area:` labels.
- A Python + Soroban contract test suite run by CI.

## Gaps (and how this plan closes them)

- **Stellar-specific framing** — the README now has a "Stellar & Soroban focus"
  section and a "Wave contributors: start here" pointer.
- **Wave label** — the `Stellar Wave` label is added and applied to the curated
  issues below.
- **Repository topics** — set to Stellar/Soroban/monitoring terms so the project
  is discoverable.

## Wave issue plan

Curated, unassigned issues labelled `Stellar Wave` (plus `complexity:` and
`area:`). Start here:

- **Good first issue**
  - [#201](https://github.com/Optimus-Primex/Primus/issues/201) — Filter Soroban
    contract events by topic (`area: monitoring`, easy)
  - [#203](https://github.com/Optimus-Primex/Primus/issues/203) — Validate
    Stellar strkeys with checksum verification (`area: security`, easy)
- **Stellar/Soroban checks**
  - [#200](https://github.com/Optimus-Primex/Primus/issues/200) — SEP-10
    authentication endpoint monitoring
  - [#199](https://github.com/Optimus-Primex/Primus/issues/199) — Stellar ledger
    close time and consensus health
  - [#196](https://github.com/Optimus-Primex/Primus/issues/196) — SEP-41 / SAC
    token balances
  - [#198](https://github.com/Optimus-Primex/Primus/issues/198) — Multi-provider
    Soroban RPC failover
- **Deeper work**
  - [#195](https://github.com/Optimus-Primex/Primus/issues/195) — Soroban
    contract state check (`getContractData`)

Everything else in the tracker stays open but is outside the active Wave set.

## Maintainer commitments

- New issues triaged and labelled within **2 business days**.
- Pull requests get a first review within **3 business days**.
- Every Wave issue carries acceptance criteria and a verification command; ask in
  the issue if anything is ambiguous.
- One issue per pull request; assign yourself before starting.

## Before submitting

- Confirm the `Stellar Wave` label is applied to the issues above.
- Confirm CI is green on `main`.
- Confirm repository topics are set.
- Keep `main` releasable — CI must pass before merge.
