# Changelog

All notable changes to Primus are documented here. This project follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- Monitor `expected_status` accepts an HTTP status code or inclusive range
  (for example `"200-299"`), with validation, normalisation and migration of
  existing single-code values.

### Fixed

- Validate Stellar account and contract identifiers with their StrKey checksums,
  including issued-asset issuer accounts.

## [0.1.0] - 2026-10-21

### Added

- Stellar/Soroban check types: Horizon ledger lag, Soroban RPC health,
  contract events, account balance and issued assets.
- `contracts/primus-registry`, a Soroban registry for monitor status, plus a
  Python `publish-status` command and an opt-in publish-after-check hook.
- Live testnet deployment of the registry with a verified `report` transaction.
- Redirect-aware SSRF protection: every redirect hop is re-validated.
- Tests for check types, the registry publisher, SSRF redirects and the
  scheduler (131 tests).

### Fixed

- The in-process scheduler now starts under Gunicorn/WSGI when enabled.
- Package discovery now includes the Stellar check-type plugins in wheels.
- `.env` files are loaded, and the placeholder user-agent URL was corrected.
- New `pip-audit` advisories in Werkzeug and python-dotenv were resolved.

### Documentation

- Canonical Optimus-Primex URLs, Stellar setup, registry deployment/publishing
  and updated security/performance notes.
