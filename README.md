# Yasora AgentGuard

A small local-first coordination ledger for coding agents working in parallel. Claim a task and its file or directory scopes before editing, reject duplicate tasks and overlapping writers, and retain a review trail when work finishes. Independent tasks may run concurrently.

**Status:** runnable baseline with a Factory Droid `audit` contribution (see `evidence/droid-implementation.txt`). No private product code was used. See the independent release review in `evidence/release-review.txt`.

## Quickstart

Requires Python 3.10+, Git on PATH for audit/tests, and a local filesystem. No packages, servers, keys or network required. Run all agents from the same directory with the same database (or supply the same absolute `--db` path before the command).

```sh
python3 -m unittest discover -s tests -v
python3 agentguard.py claim UI-1 --owner droid-a --scope src/ui
python3 agentguard.py claim API-1 --owner droid-b --scope src/api
# Intentionally refused: overlaps UI-1.
python3 agentguard.py claim UI-2 --owner droid-b --scope src/ui/buttons.py
python3 agentguard.py status
# Advisory read-only check: list changed paths outside UI-1's admitted scopes.
# Run before completing the task; audit requires an active task and exits
# nonzero (1) when changed paths outside the scopes exist. In a shared
# checkout another agent's changes may be reported, so prefer isolated,
# clean worktrees per agent and keep a shared ledger outside them.
python3 agentguard.py audit UI-1 --owner droid-a --repo .
# Example only: replace this description with real test/review evidence.
# Complete only if audit succeeded and real review/test evidence is available.
python3 agentguard.py complete UI-1 --owner droid-a --evidence 'reviewed test results'
python3 agentguard.py history
```

An abandoned task releases its scopes but remains in the history. Use `abandon TASK --owner OWNER --reason REASON` only after confirming the old writer has stopped. A reviewed retry uses a fresh ID. There is intentionally no automatic expiry that could silently let two writers overlap.

## Design and limits

SQLite `BEGIN IMMEDIATE` serializes claim and finish decisions across cooperating processes. Task IDs are unique. Path matching is lexical, repository-relative, case-folded and segment-aware. This is conservative on case-sensitive filesystems. It does not resolve symlinks or Unicode aliases. The advisory audit checks Git-reported working-tree changes, not committed history, ignored files, or files hidden from Git status by index flags. Submodule changes are reported at the submodule path level, not individual files inside it. Case-folded matching intentionally treats differently cased paths as equivalent, even on case-sensitive filesystems. Do not use symlinked scope paths; use a single checkout and a shared local database. No distributed guarantees, process fencing, authentication, tamper-proof audit, or OS file enforcement are provided. Owner IDs are labels, not secrets or credentials. All writers must cooperate. Completion evidence is caller-supplied; the ledger does not prove that tests passed. A successful claim is necessary under this workflow, not sufficient for code review or security approval. Never store credentials or sensitive logs in evidence.

## Factory Droid contribution

`DROID_TASK.md` specified a read-only Git working-tree scope audit. It is implemented as `audit TASK --owner OWNER --repo REPO` in `agentguard.py`: verify the task is active and owned by the caller, require `--repo` to be the Git top-level root, read `git status -z --porcelain=v1 --untracked-files=all` (no shell, explicit timeout), and compare each changed path — including both sides of renames — against the admitted scopes with segment-aware containment. It prints allowed and outside paths as JSON and exits 1 when any outside path exists; Git errors, timeouts, and malformed output are refused rather than silently passed. The audit CLI opens an existing ledger read-only and runs Git with optional locks disabled. Use only trusted local repositories and Git configuration. It is an advisory check, not an OS sandbox or proof of authorship. In a shared checkout, other agents' changes can be reported as outside; prefer isolated clean worktrees per agent and a shared ledger outside those worktrees. Existing tests plus reproducible temporary-repository audit tests run with:

```sh
python3 -m unittest discover -s tests -v
```

See `evidence/README.md` for honest provenance and `evidence/droid-implementation.txt` for the implementation record.

## License

MIT — see [LICENSE](LICENSE).
