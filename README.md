# Yasora AgentGuard

A small local-first coordination ledger for coding agents working in parallel. Claim a task and its file or directory scopes before editing, reject duplicate tasks and overlapping writers, and retain a review trail when work finishes. Independent tasks may run concurrently.

**Status:** runnable ChatGPT-prepared baseline; Factory Droid contribution pending. This is not yet a Guild submission. No private product code was used. No repository has been published.

## Quickstart

Requires Python 3.10+ and a local filesystem. No packages, servers, keys or network required. Run all agents from the same directory with the same database (or supply the same absolute `--db` path before the command).

```sh
python3 -m unittest discover -s tests -v
python3 agentguard.py claim UI-1 --owner droid-a --scope src/ui
python3 agentguard.py claim API-1 --owner droid-b --scope src/api
# Intentionally refused: overlaps UI-1.
python3 agentguard.py claim UI-2 --owner droid-b --scope src/ui/buttons.py
python3 agentguard.py status
# Example only: replace this description with real test/review evidence.
python3 agentguard.py complete UI-1 --owner droid-a --evidence 'reviewed test results'
python3 agentguard.py history
```

An abandoned task releases its scopes but remains in the history. Use `abandon TASK --owner OWNER --reason REASON` only after confirming the old writer has stopped. A reviewed retry uses a fresh ID. There is intentionally no automatic expiry that could silently let two writers overlap.

## Design and limits

SQLite `BEGIN IMMEDIATE` serializes claim and finish decisions across cooperating processes. Task IDs are unique. Path matching is lexical, repository-relative, case-folded and segment-aware. This is conservative on case-sensitive filesystems. It does not resolve symlinks, Unicode aliases, Git rename operations or writes outside declared scopes. Do not use symlinked scope paths; use a single checkout and a shared local database. No distributed guarantees, process fencing, authentication, tamper-proof audit, or OS file enforcement are provided. Owner IDs are labels, not secrets or credentials. All writers must cooperate. Completion evidence is caller-supplied; the ledger does not prove that tests passed. A successful claim is necessary under this workflow, not sufficient for code review or security approval. Never store credentials or sensitive logs in evidence.

## Factory Droid contribution

See `DROID_TASK.md` for a substantive feature to implement with an authorized Factory Free session: a read-only Git working-tree scope audit that detects undeclared changes before completion. See `evidence/README.md` for honest provenance. The baseline works without that feature; the Droid task adds useful verification rather than a cosmetic change.

## License

MIT (proposed for owner review before publication).
