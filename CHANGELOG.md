# Changelog

All notable changes to YasGuard (formerly `yasora-agentguard`) are documented in this file.

## [Unreleased]
- `status --table` monitoring view with STALE lease flag.
- Multi-process stress tests (`tests/test_stress.py`), `scripts/dogfood.py`, macOS Intel + wheel-install CI steps.
- `check` / `backup` commands, `yasguard-mcp` stdio MCP server, `scripts/upgrade_check.py`, `docs/SECURITY_TEST_MAP.md`.
- `docs/ACCEPTANCE_MATRIX.md`, real-agent evidence under `evidence/integration/`.

## [0.1.0] - 2026-12-22

### Added
- Zero-dependency Python packaging (`pyproject.toml`) with `yasguard` CLI entry point (`agentguard:main`, Python >=3.10).
- Cross-platform GitHub Actions CI workflow (`.github/workflows/ci.yml`) running `python3 -m unittest discover -s tests -v` on `ubuntu-latest`, `macos-latest`, and `windows-latest`.
- Stage 1 coordination primitives: repo/worktree/branch identity, leases (`--lease-seconds`), `heartbeat`, `renew`, `reclaim`, monotonic `fencing_token` enforcement, append-only SQLite `events` table, SHA-256 `test-receipt` / `verify-receipt`, and committed-diff (`--diff`) + symlink escape `audit`.
- Task dependencies (`--depends-on`), structured `handover` events, and independent `review` gates (`--requires-review` rejecting self-acceptance).
- Documentation suite: `docs/INTEGRATION_MATRIX.md`, `docs/RECONCILIATION_PLAN.md`, `PROJECT_STATUS.md`, and `SECURITY.md`.

### Changed
- Reconciled `origin/main` (`cc56576`, 49 tests including Factory Droid `audit` and ChatGPT release-review regressions) with `master` (`6d906dd`, Stage 1 coordination) into `main` non-destructively (67/67 tests passing).
- Aligned repository branding to **YasGuard — AI Agent Governance & Development Coordination** under the MIT License (`LICENSE`).
