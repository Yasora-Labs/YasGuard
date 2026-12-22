# Git History Reconciliation Plan

- **Integration branch:** `integration/reconcile-main-master` (branched non-destructively from local `master` at `6d906dd`)
- **Local `master`:** `6d906dd` (57 tests — Stage 1 leases, fencing tokens, append-only events, SHA-256 test receipts, committed-diff `--diff` audit, working-tree/committed symlink escape checks, repo/worktree/branch identity, legacy DB migration)
- **Remote `origin/main`:** `cc56576` (49 tests — 44 baseline/Droid audit tests + 5 independent ChatGPT release-review regressions in `tests/test_release_review.py`)
- **Root cause of divergence:** `origin/main` and local `master` have separate root histories (`7fc1970` vs `82b1601`) and cannot fast-forward.

## Reconciliation Strategy

1. **Preserve both histories non-destructively:** Neither `master` nor `origin/main` was modified. All reconciliation work is isolated on `integration/reconcile-main-master`.
2. **Restore unique `origin/main` artifacts:**
   - `tests/test_release_review.py` (5 independent release-review regression tests)
   - `evidence/release-review.txt` (independent release review record)
   - `evidence/baseline-demo.txt` (baseline CLI demonstration)
3. **Integrate `origin/main` release-review hardening into `agentguard.py`:**
   - Reject unrecognized `git status -z` status codes and nonportable paths (`scope(path)` validation instead of backslash-to-slash rewriting).
   - Parse both source and destination paths for all `R` and `C` status codes (`b'R' in status or b'C' in status`).
   - Strip inherited `GIT_*` environment overrides in `_git_env()` while setting `GIT_OPTIONAL_LOCKS=0`, and pass `-c core.fsmonitor=false` in `_run_git_status_z()`.
   - Refuse missing ledger databases in `main()` for `audit` and `verify-receipt` without creating parent directories or empty SQLite files.
4. **Retain all `master` Stage 1 features and add remaining coordination primitives:**
   - Task dependencies (`depends_on` validation in `claim` blocking until dependencies are `completed` and, if `requires_review` is set, `accepted`).
   - Structured agent handovers (`handover` command/API recording an append-only checksummed event referencing task, commit SHA, scope, and optional verified test receipt).
   - Independent review / acceptance gate (`requires_review` flag on `claim` + `review` command/API preventing self-acceptance when independent review is required).

## Attribution & License Check

- `LICENSE` is identical on both `origin/main` and `master`: **MIT License**, `Copyright (c) 2026 YasoraLabs contributors`.
- Attribution preserved for:
  - Baseline & independent release-review regressions (`ChatGPT`, `tests/test_release_review.py`, `evidence/release-review.txt`)
  - Git scope audit implementation (`Factory Droid v1.33.0`, `evidence/droid-implementation.txt`)
  - Stage 1 coordination, reconciliation, and cross-platform QA (`YasoraLabs contributors` / Antigravity)

## Owner Review Checklist Before Merging to `main`

- [ ] Review diff between `origin/main` (`cc56576`) and `integration/reconcile-main-master`.
- [ ] Confirm whether `main` should fast-forward/merge from `integration/reconcile-main-master` (e.g., `git merge --allow-unrelated-histories` or branch replacement with owner approval).
- [ ] Confirm final public MIT license wording and release notes before any push.
