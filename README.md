<p align="center"><img src="assets/icon.svg" width="96" alt="YasGuard logo"></p>

# YasGuard — AI Agent Governance & Development Coordination

*(Formerly `yasora-agentguard`)*

A small, local-first cooperative coordination ledger for coding agents working in parallel. Claim a task and its file or directory scopes before editing, reject duplicate tasks and overlapping writers, and retain a review trail when work finishes. Independent tasks may run concurrently.

**Status:** runnable local baseline with Stage 1 coordination primitives (`claim`, `heartbeat`, `renew`, `reclaim`, `depends_on`, `handover`, `review`, `test-receipt`, `complete`, `release`, `abandon`, `status`, `history`) and a Factory Droid `audit` contribution (see `evidence/droid-implementation.txt`). YasGuard provides **advisory coordination safeguards**, **NOT** an OS security sandbox, process isolator, or authentication boundary. No private product code was used.

## Reproducible Setup & Usage

Requires **Python 3.10+**, **Git** on `PATH` (for `audit` and tests), and a local filesystem. Zero third-party packages, servers, API keys, or network access are required.

```sh
# 1. Verify the local installation (no network or external dependencies)
python3 -m unittest discover -s tests -v

# Optional: install the zero-dependency CLI package into a virtual environment
python3 -m venv .venv && .venv/bin/pip install --no-deps .
yasguard --help
```

All commands below work identically via `yasguard ...` (when installed) or `python3 agentguard.py ...` (direct stdlib invocation):

```sh

# 2. Claim tasks with optional lease, dependencies, and independent review gate
python3 agentguard.py claim UI-1 --owner droid-a --scope src/ui --repo . --lease-seconds 300 --requires-review
python3 agentguard.py claim API-1 --owner droid-b --scope src/api --repo . --lease-seconds 300
# Intentionally refused: overlaps UI-1.
python3 agentguard.py claim UI-2 --owner droid-b --scope src/ui/buttons.py

# 3. Maintain lease and check status
python3 agentguard.py heartbeat UI-1 --owner droid-a --fencing-token 1
python3 agentguard.py renew UI-1 --owner droid-a --lease-seconds 300 --fencing-token 1
python3 agentguard.py status

# 4. Advisory Git scope audit (working tree or committed diff)
# Exits nonzero (1) when changed paths or escaping symlinks exist outside scopes.
python3 agentguard.py audit UI-1 --owner droid-a --repo .
python3 agentguard.py audit UI-1 --owner droid-a --repo . --diff HEAD~1..HEAD

# 5. Record a checksummed test receipt and structured handover
python3 agentguard.py test-receipt UI-1 --owner droid-a --command 'python3 -m unittest' --exit-code 0 --summary '91 tests ok' --fencing-token 1
python3 agentguard.py handover UI-1 --from-owner droid-a --to-owner reviewer-b --summary 'ready for review' --commit 6d906dd --test-receipt 2 --fencing-token 1

# 6. Complete, independently review, and unblock dependent tasks
python3 agentguard.py complete UI-1 --owner droid-a --evidence 'all 91 tests ok' --fencing-token 1
python3 agentguard.py review UI-1 --reviewer reviewer-b --decision accepted --notes 'verified scope and tests'
python3 agentguard.py claim UI-NEXT --owner droid-a --scope src/ui --depends-on UI-1
python3 agentguard.py history
```

Run all cooperating agents against the same `--db` path (default `.agentguard/state.sqlite3`). For multi-worktree setups, place the shared `--db` outside individual Git worktrees.

See [docs/INTEGRATION_MATRIX.md](docs/INTEGRATION_MATRIX.md) for tool interoperability and platform acceptance status, and [docs/RECONCILIATION_PLAN.md](docs/RECONCILIATION_PLAN.md) for the `origin/main` + `master` reconciliation plan.

An abandoned or released task releases its scopes but remains in the history. Use `release TASK --owner OWNER --reason REASON` or `abandon TASK --owner OWNER --reason REASON` only after confirming the old writer has stopped. Tasks without `--lease-seconds` have no automatic expiry; tasks with `--lease-seconds` can only be reclaimed via `reclaim` after `lease_expires_at` has passed, which increments the monotonic `fencing_token` and rejects stale-token writes. A reviewed retry uses a fresh ID.

## Multi-worker workflow (worktrees, one shared ledger)

Give every agent its own `git worktree` and point all of them at **one** ledger with an absolute `--db`
(the default `.agentguard/state.sqlite3` is per-directory). Each agent claims before editing, heartbeats,
audits before committing, and completes; a different agent reviews when `--requires-review` is set.

```sh
yasguard --db /abs/ledger.sqlite3 claim api --owner alice --scope api --repo . --lease-seconds 600
yasguard --db /abs/ledger.sqlite3 status --table      # monitoring view; STALE = expired lease, reclaimable
python3 scripts/dogfood.py                            # reproducible 3-worktree scenario (conflict, crash, review)
```

Agent instructions to paste into `AGENTS.md`/`CLAUDE.md`/`GEMINI.md`: "Before editing, run `yasguard claim`;
if it exits 2 stop and report. Run `yasguard audit` before every commit. Never edit outside your scope."
Verified agents are listed in `docs/INTEGRATION_MATRIX.md`; enforcement is cooperative, not an OS sandbox.

### Backup, integrity, MCP

```sh
yasguard --db /abs/ledger.sqlite3 check                  # PRAGMA integrity_check + counts
yasguard --db /abs/ledger.sqlite3 backup /abs/bak.sqlite3 # consistent online copy, never overwrites
yasguard-mcp --db /abs/ledger.sqlite3                     # minimal stdio MCP server (status, claim, heartbeat, audit, complete)
```
Restore = stop agents, copy the backup over the ledger, run `check`. MCP config example:
`{"mcpServers":{"yasguard":{"command":"yasguard-mcp","args":["--db","/abs/ledger.sqlite3"]}}}`. The MCP server is as advisory as the CLI.
See `docs/SECURITY_TEST_MAP.md` for what is tested and what is not claimed (no sandbox, no tamper-proofing).

## Design and limits

SQLite `BEGIN IMMEDIATE` serializes claim, heartbeat, renew, reclaim, release, finish, and audit-event decisions across cooperating local processes. Task IDs are unique. Path matching is lexical, repository-relative, case-folded and segment-aware. Audit checks both working-tree changes (`git status -z`) and committed diffs (`git diff --raw -z --diff`), including both sides of renames and symlink target containment within the repository and admitted scopes. The `events` table uses SQLite `BEFORE UPDATE`/`BEFORE DELETE` triggers to enforce append-only behavior inside SQLite and stores SHA-256 checksums for `test-receipt` metadata. No distributed guarantees, OS-level security enforcement, process fencing, authentication, tamper-proof filesystem audit, or Orca focus control are provided. Owner IDs are cooperative labels, not secrets or credentials. All writers must cooperate. Completion evidence and test receipts are caller-supplied; the ledger does not execute tests or prove authorship. Never store credentials or sensitive logs in evidence.

## Factory Droid contribution

`DROID_TASK.md` specified a read-only Git working-tree scope audit. It is implemented as `audit TASK --owner OWNER --repo REPO` in `agentguard.py`: verify the task is active and owned by the caller, require `--repo` to be the Git top-level root, read `git status -z --porcelain=v1 --untracked-files=all` (no shell, explicit timeout), and compare each changed path — including both sides of renames — against the admitted scopes with segment-aware containment. It prints allowed and outside paths as JSON and exits 1 when any outside path exists; Git errors, timeouts, and malformed output are refused rather than silently passed. Audit records an `audit` event row in the ledger `events` table, and never mutates the Git index or working tree (it runs Git with optional locks disabled). It is an advisory check, not an OS sandbox or proof of authorship. In a shared checkout, other agents' changes can be reported as outside; prefer isolated clean worktrees per agent and a shared ledger outside those worktrees. Existing tests plus reproducible temporary-repository audit tests run with:

```sh
python3 -m unittest discover -s tests -v
```

See `evidence/README.md` for honest provenance and `evidence/droid-implementation.txt` for the implementation record.

## License

MIT License — see [LICENSE](LICENSE).
