# Security Policy — Yasora AgentGuard

## Scope and Threat Model

Yasora AgentGuard is a local-first coordination ledger for cooperating coding agents.

- **Atomic ledger admission:** Uses SQLite `BEGIN IMMEDIATE` transactions to serialize `claim`, `complete`, and `abandon` operations across cooperating processes on a local filesystem.
- **Cooperative metadata:** `--owner` values are cooperative labels, not credentials, secrets, or cryptographic identities.
- **Not a security sandbox:** AgentGuard does not provide OS-level file enforcement, process fencing, authentication, tamper-proof audit logs, or distributed locking.
- **Path matching:** Lexical, repository-relative, case-folded, and segment-aware. It does not resolve symlinks or Unicode aliases.

## `audit` Command Guarantees and Limits

- Read-only advisory check; does not mutate the SQLite ledger, `.git/index` (`GIT_OPTIONAL_LOCKS=0`), or the working tree.
- Executes local `git` directly without a shell and with an explicit 10-second timeout.
- Fails closed (exit status 2) on missing or inactive tasks, owner mismatch, non-Git or non-top-level paths, Git failures or timeouts, missing `git` binary, and malformed `git status -z` output.
- Exits 1 when changed paths outside the task's admitted scopes are detected.

## Operational Hygiene

- Never store credentials, tokens, personal paths, emails, or sensitive logs in `--evidence`, `--reason`, or `evidence/`.
- Do not use symlinked scope paths.
- For per-agent `audit` checks, prefer isolated, clean Git worktrees per agent with a shared ledger database outside the worktrees.

## Reporting

Once the canonical public repository is published under `Yasora-Labs`, report security issues through the repository's maintainers or GitHub security advisories.
