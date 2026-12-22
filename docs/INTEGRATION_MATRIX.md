# Tool Interoperability & Platform Acceptance Matrix

YasGuard (formerly `yasora-agentguard`) is a **local-first, cooperative advisory coordination ledger** using Python's standard library (`sqlite3`, `subprocess`, `argparse`, `hashlib`) and local `git`. It is **not** an OS security sandbox, process isolator, or authentication boundary.

## Tool & Agent Interoperability Matrix

| Tool / Workflow | Status | Integration Mechanism | Notes & Boundaries |
| --- | --- | --- | --- |
| **Local CLI agents** | **Verified integration** | Direct CLI (`python3 agentguard.py ... --db <path>`) | Tested end-to-end via `tests/test_agentguard.py` and `tests/test_release_review.py`. |
| **Factory Droid** | **Verified integration** | CLI + `DROID_TASK.md` scope audit | Implemented `audit` command and 33 audit/regression tests (`evidence/droid-implementation.txt`). |
| **Google Antigravity** | **Verified integration** | Direct CLI + Python `unittest` in workspace | Reconciled `origin/main` + `master`, added `depends_on`, `handover`, `review`, and cross-platform QA tests. |
| **Orca** | **Conceptual compatibility** | Shared `--db` path across Orca worktrees + CLI | Works as a cooperative ledger alongside Orca worktree orchestration; does not control Orca UI, focus, or terminals. |
| **Claude Code** | **Conceptual compatibility** | Shell tool / hooks invoking `agentguard.py` | Can call `claim`, `heartbeat`, `audit`, `handover`, `complete` via CLI; no native plugin bundled. |
| **OpenAI Codex** | **Conceptual compatibility** | Shell tool invoking `agentguard.py` | Can call CLI commands in isolated worktrees with a shared `--db`; no native wrapper bundled. |
| **GitHub Copilot** | **Conceptual compatibility** | Terminal / agent mode invoking `agentguard.py` | Can invoke CLI in local workspace or CI; no IDE extension bundled. |
| **MCP-enabled workflows** | **Conceptual compatibility** | Thin MCP wrapper around `Guard` or CLI | No MCP server is shipped in this MIT stdlib baseline; wrapping `Guard` methods is straightforward. |

## Platform Acceptance Matrix

Allowed statuses: `PASS` / `FAIL` / `BLOCKED` / `NOT TESTED` / `NOT APPLICABLE`.

| Platform / Target | Status | Scope & Evidence |
| --- | --- | --- |
| **macOS (arm64, local Python 3.15 + Git)** | **PASS** | Full `python3 -m unittest discover -s tests -v` suite executed locally on `integration/reconcile-main-master`. |
| **Linux (POSIX filesystem / Git)** | **NOT TESTED** | Portable POSIX/SQLite code paths and `scope()` grammar are designed for Linux, but no Linux runner was executed in this workspace. |
| **Windows (NTFS / case-insensitive paths)** | **NOT TESTED** | Cross-platform path rejection tests (`C:\...`, UNC, backslashes, case-folding) pass via unit tests on macOS; no native Windows runner was executed. |
| **Network / Remote / Multi-host distributed locks** | **NOT APPLICABLE** | AgentGuard is intentionally local-first (single-host SQLite `BEGIN IMMEDIATE`); distributed locking is out of scope. |
