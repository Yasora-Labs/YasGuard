# Tool Interoperability & Platform Acceptance Matrix

YasGuard (formerly `yasora-agentguard`) is a **local-first, cooperative advisory coordination ledger** using Python's standard library (`sqlite3`, `subprocess`, `argparse`, `hashlib`) and local `git`. It is **not** an OS security sandbox, process isolator, or authentication boundary.

## Tool & Agent Interoperability Matrix

| Tool / Workflow | Status | Integration Mechanism | Notes & Boundaries |
| --- | --- | --- | --- |
| **Local CLI agents** | **Verified integration** | Direct CLI (`python3 agentguard.py ... --db <path>`) | Tested end-to-end via `tests/test_agentguard.py` and `tests/test_release_review.py`. |
| **Factory Droid** | **Verified (earlier build); re-run BLOCKED 2026-12-22** | CLI + `DROID_TASK.md` scope audit | Implemented `audit` command and 33 audit/regression tests (`evidence/droid-implementation.txt`). |
| **Google Antigravity** | **Verified integration (2026-12-22)** | `agy -p` in a worktree calling `yasguard claim` + `audit` against the shared ledger (clean audit, token 2) | Reconciled `origin/main` + `master`, added `depends_on`, `handover`, `review`, and cross-platform QA tests. |
| **Claude Code** | **Verified integration (2026-12-22)** | `claude -p` in a worktree calling the pipx-installed `yasguard` | Real run claimed a scope; `audit` correctly caught two stray out-of-scope files and the agent stopped. `evidence/integration/claude-code-real-run.txt`. Partial: complete/overlap steps not reached in that run. |
| **OpenAI Codex** | **Conceptual compatibility** | Shell tool invoking `agentguard.py` | Can call CLI commands in isolated worktrees with a shared `--db`; no native wrapper bundled. |
| **GitHub Copilot** | **Conceptual compatibility** | Terminal / agent mode invoking `agentguard.py` | Can invoke CLI in local workspace or CI; no IDE extension bundled. |
| **MCP-enabled workflows** | **Verified integration (2026-12-22)** | `yasguard-mcp` stdio server (5 tools) added to this repo; driven by real Claude Code `--mcp-config` | Claim, overlap denial and status verified through a real MCP client (`evidence/integration/claude-code-mcp-real-run.txt`) plus protocol tests. Antigravity MCP re-test 2026-12-22: `agy mcp add` accepted the server, but the run failed with HTTP 429 (AI credits exhausted), so BLOCKED (`evidence/integration/antigravity-mcp-blocked.txt`). Copilot not installed. No other MCP client tested. |
| **Orca worktrees** | **Verified (2026-12-22)** | Two Orca-managed worktrees (`orca worktree create`) on one ledger | Overlap denied, stray write caught by audit (`evidence/integration/orca-worktrees-run.txt`). No Orca-native plugin. |

Factory Droid on 2026-12-22: `droid exec` returned HTTP 402 (no active subscription) so no new run was possible (`evidence/integration/factory-droid-blocked.txt`). Copilot: no CLI installed; remains conceptual. OpenAI Codex skipped per owner policy.

## Platform Acceptance Matrix

Allowed statuses: `PASS` / `FAIL` / `BLOCKED` / `NOT TESTED` / `NOT APPLICABLE`.

| Platform / Target | Status | Scope & Evidence |
| --- | --- | --- |
| **macOS (arm64, local Python 3.15 + Git; CI `macos-latest`)** | **PASS (local & CI 3.10) / PENDING (CI 3.12)** | Full `python3 -m unittest discover -s tests -v` suite executed locally. CI run `51125115471`: `macos-latest` Python 3.10 **PASS**; Python 3.12 queued. |
| **macOS (Intel, CI `macos-15-intel`)** | **PASS** | CI run `51125115471`: both Python 3.10 and 3.12 **PASS**. |
| **Linux (CI `ubuntu-latest`, Python 3.10/3.12)** | **PASS** | CI run `51125115471`: both Python 3.10 and 3.12 **PASS**. |
| **Windows (CI `windows-latest`, Python 3.10/3.12)** | **PASS** | CI run `51125115471`: both Python 3.10 and 3.12 **PASS**. |
| **Network / Remote / Multi-host distributed locks** | **NOT APPLICABLE** | AgentGuard is intentionally local-first (single-host SQLite `BEGIN IMMEDIATE`); distributed locking is out of scope. |
