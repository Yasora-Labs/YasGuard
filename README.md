# Yasora AgentGuard

A small local-first coordination ledger for coding agents working in parallel. Claim a task and its file or directory scopes before editing, reject duplicate tasks and overlapping writers, and retain a review trail when work finishes. Independent tasks may run concurrently.

**Status:** runnable baseline with a Factory Droid `audit` contribution (see `evidence/droid-implementation.txt`). This is not yet a Guild submission. No private product code was used. No repository has been published.

## Quickstart

Requires Python 3.10+ and a local filesystem. No packages, servers, keys or network required. Run all agents from the same directory with the same database (or supply the same absolute `--db` path before the command).

```sh
python3 -m unittest discover -s tests -v
python3 agentguard.py claim UI-1 --owner droid-a --scope src/ui --repo . --lease-seconds 300
python3 agentguard.py claim API-1 --owner droid-b --scope src/api --repo . --lease-seconds 300
# Intentionally refused: overlaps UI-1.
python3 agentguard.py claim UI-2 --owner droid-b --scope src/ui/buttons.py
python3 agentguard.py heartbeat UI-1 --owner droid-a --fencing-token 1
python3 agentguard.py renew UI-1 --owner droid-a --lease-seconds 300 --fencing-token 1
python3 agentguard.py status
# Advisory read-only Git check: list changed paths outside UI-1's admitted scopes.
# Supports working-tree changes or committed diffs (--diff base..head).
# Exits nonzero (1) when changed paths or escaping symlinks exist outside scopes.
python3 agentguard.py audit UI-1 --owner droid-a --repo .
python3 agentguard.py audit UI-1 --owner droid-a --repo . --diff HEAD~1..HEAD
# Record and verify a test receipt (SHA-256 checksum over canonical metadata).
python3 agentguard.py test-receipt UI-1 --owner droid-a --command 'python3 -m unittest' --exit-code 0 --summary '57 tests ok' --fencing-token 1
# Example only: replace this description with real test/review evidence.
python3 agentguard.py complete UI-1 --owner droid-a --evidence 'reviewed test results' --fencing-token 1
python3 agentguard.py history
```

An abandoned or released task releases its scopes but remains in the history. Use `release TASK --owner OWNER --reason REASON` or `abandon TASK --owner OWNER --reason REASON` only after confirming the old writer has stopped. Tasks without `--lease-seconds` have no automatic expiry; tasks with `--lease-seconds` can only be reclaimed via `reclaim` after `lease_expires_at` has passed, which increments the monotonic `fencing_token` and rejects stale-token writes. A reviewed retry uses a fresh ID.

## Design and limits

SQLite `BEGIN IMMEDIATE` serializes claim, heartbeat, renew, reclaim, release, finish, and audit-event decisions across cooperating local processes. Task IDs are unique. Path matching is lexical, repository-relative, case-folded and segment-aware. Audit checks both working-tree changes (`git status -z`) and committed diffs (`git diff --raw -z --diff`), including both sides of renames and symlink target containment within the repository and admitted scopes. The `events` table uses SQLite `BEFORE UPDATE`/`BEFORE DELETE` triggers to enforce append-only behavior inside SQLite and stores SHA-256 checksums for `test-receipt` metadata. No distributed guarantees, OS-level security enforcement, process fencing, authentication, tamper-proof filesystem audit, or Orca focus control are provided. Owner IDs are cooperative labels, not secrets or credentials. All writers must cooperate. Completion evidence and test receipts are caller-supplied; the ledger does not execute tests or prove authorship. Never store credentials or sensitive logs in evidence.

## Factory Droid contribution

`DROID_TASK.md` specified a read-only Git working-tree scope audit. It is implemented as `audit TASK --owner OWNER --repo REPO` in `agentguard.py`: verify the task is active and owned by the caller, require `--repo` to be the Git top-level root, read `git status -z --porcelain=v1 --untracked-files=all` (no shell, explicit timeout), and compare each changed path — including both sides of renames — against the admitted scopes with segment-aware containment. It prints allowed and outside paths as JSON and exits 1 when any outside path exists; Git errors, timeouts, and malformed output are refused rather than silently passed. Audit never mutates the ledger, the Git index, or the working tree (it runs Git with optional locks disabled). It is an advisory check, not an OS sandbox or proof of authorship. In a shared checkout, other agents' changes can be reported as outside; prefer isolated clean worktrees per agent and a shared ledger outside those worktrees. Existing tests plus reproducible temporary-repository audit tests run with:

```sh
python3 -m unittest discover -s tests -v
```

See `evidence/README.md` for honest provenance and `evidence/droid-implementation.txt` for the implementation record.

## License

MIT (proposed for owner review before publication).
