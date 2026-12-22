# Security Policy — Yasora AgentGuard

## Scope and Threat Model

Yasora AgentGuard is a local-first coordination ledger for cooperating coding agents.

- **Atomic ledger admission:** Uses SQLite `BEGIN IMMEDIATE` transactions to serialize `claim`, `heartbeat`, `renew`, `reclaim`, `release`, `complete`, `abandon`, `test-receipt`, `handover`, and `review` operations across cooperating processes on a local filesystem.
- **Cooperative metadata:** `--owner`, `--from-owner`, `--to-owner`, and `--reviewer` values are cooperative labels, not credentials, secrets, or cryptographic identities.
- **Independent review gate:** When a task is claimed with `--requires-review`, `review` rejects self-acceptance (`reviewer == owner`) at the ledger layer; this is a cooperative workflow guard, not cryptographic identity verification.
- **Cooperative fencing tokens and leases:** Monotonically increasing `fencing_token` values and `lease_expires_at` timestamps detect stale writers at the SQLite ledger layer; they are not OS-level process fencing or distributed locks.
- **Not a security sandbox:** AgentGuard does not provide OS-level security enforcement, process isolation, authentication, tamper-proof filesystem audit logs, distributed guarantees, or Orca focus control.
- **Path matching:** Lexical, repository-relative, case-folded, and segment-aware. `audit` checks symlink targets for working-tree and committed diffs (`--diff`) so symlinks escaping the repository root or admitted scopes are flagged as outside.

## `audit` Command Guarantees and Limits

- Does not mutate `.git/index` (`GIT_OPTIONAL_LOCKS=0`) or the working tree; records an append-only `audit` event in the SQLite `events` table.
- Executes local `git` directly without a shell and with an explicit 10-second timeout.
- Fails closed (exit status 2) on missing or inactive tasks, owner mismatch, stale fencing token, invalid `--diff` range, non-Git or non-top-level paths, Git failures or timeouts, missing `git` binary, and malformed `git status -z` or `git diff --raw -z` output.
- Exits 1 when changed paths or escaping symlinks outside the task's admitted scopes are detected.

## Operational Hygiene

- Never store credentials, tokens, personal paths, emails, or sensitive logs in `--evidence`, `--reason`, or `evidence/`.
- Do not use symlinked scope paths.
- For per-agent `audit` checks, prefer isolated, clean Git worktrees per agent with a shared ledger database outside the worktrees.

## Reporting

Once the canonical public repository is published under `Yasora-Labs`, report security issues through the repository's maintainers or GitHub security advisories.
