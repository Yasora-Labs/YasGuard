# YasGuard Acceptance Matrix

Statuses: PASS / FAIL / BLOCKED / NOT TESTED / NOT APPLICABLE. Updated 2026-12-22 against the commit containing this file.
Unit tests are not user-journey tests; emulator is not device; browser is not native. Columns abbreviated:
Impl, Build, Inst(allation), Launch, Core, UI (CLI table output; no GUI/dashboard exists), A11y, Sec(urity/privacy), Reg(ression tests), Upg(rade), Bkp (backup/recovery), Phys(ical device), Indep(endent QA), Owner.

| Platform | Impl | Build | Inst | Launch | Core | UI | A11y | Sec | Reg | Upg | Bkp | Phys | Indep | Owner |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| macOS arm64 (local, Py 3.15) | PASS | PASS | PASS (pipx) | PASS | PASS | PASS (CLI table) | NOT APPLICABLE | PASS | PASS (76) | PASS | PASS | NOT APPLICABLE | NOT TESTED | NOT TESTED |
| macOS arm64 (CI `macos-latest`) | PASS | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT APPLICABLE | NOT APPLICABLE | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT APPLICABLE | NOT TESTED | NOT TESTED |
| macOS Intel (CI `macos-15-intel`) | PASS | PASS* | PASS* | PASS* | PASS* | NOT APPLICABLE | NOT APPLICABLE | NOT TESTED | PASS* | NOT TESTED | NOT TESTED | BLOCKED (no Intel hardware) | NOT TESTED | NOT TESTED |
| Linux (CI ubuntu, Py 3.10/3.12) | PASS | PASS | PASS | PASS | PASS | NOT APPLICABLE | NOT APPLICABLE | PASS | PASS | PASS | PASS | NOT APPLICABLE | NOT TESTED | NOT TESTED |
| Windows (CI windows, Py 3.10/3.12) | PASS | PASS | PASS | PASS | PASS | NOT APPLICABLE | NOT APPLICABLE | PASS | PASS | PASS | PASS | NOT APPLICABLE | NOT TESTED | NOT TESTED |

Evidence
- Linux/Windows: CI run 51125115471 (commit 3595a75): 76 tests, dogfood, wheel install in clean venv, upgrade from 7b4c0bf wheel (`scripts/upgrade_check.py`), `check`/`backup`, pipx install smoke. Run link: https://github.com/Yasora-Labs/YasGuard/actions/runs/51125115471
- macOS Intel `*`: green on run 51122187087 (0410edd: tests, dogfood, wheel install) but the newer steps (upgrade, pipx) and the arm64 `macos-latest` jobs were still queued on run 51125115471 (GitHub macOS runner capacity). These cells are not PASS for 3595a75 until that run finishes; re-check the run link.
- macOS arm64 local: 76/76 unit tests, dogfood, `upgrade_check.py 7b4c0bf`, pipx install of the clean-clone wheel.
- Security PASS = tests listed in `docs/SECURITY_TEST_MAP.md`. Advisory only: not an OS sandbox, not tamper-proof, owners unauthenticated.
- UI/A11y: CLI only, no GUI or dashboard exists, so NOT APPLICABLE. Backup = `check`/`backup` commands, tested by round-trip restore.
- Independent QA / Owner acceptance: not performed; requests sent via coordinator.
- Real-agent evidence: `evidence/integration/` (Claude Code CLI, Claude Code MCP client, Antigravity, Orca worktrees: PASS; Factory Droid BLOCKED 402; Copilot not installed; Codex skipped by policy). Dogfood: `evidence/dogfood-run.txt`.
