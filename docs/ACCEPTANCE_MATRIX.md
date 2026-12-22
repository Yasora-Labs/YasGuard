# YasGuard Acceptance Matrix

Statuses: PASS / FAIL / BLOCKED / NOT TESTED / NOT APPLICABLE. Updated 2026-12-22 against the commit containing this file.
Unit tests are not user-journey tests; emulator is not device; browser is not native. Columns abbreviated:
Impl, Build, Inst(allation), Launch, Core, UI (CLI table output; no GUI/dashboard exists), A11y, Sec(urity/privacy), Reg(ression tests), Upg(rade), Bkp (backup/recovery), Phys(ical device), Indep(endent QA), Owner.

| Platform | Impl | Build | Inst | Launch | Core | UI | A11y | Sec | Reg | Upg | Bkp | Phys | Indep | Owner |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| macOS arm64 (Py 3.15, local) | PASS | PASS | PASS | PASS | PASS | PASS | NOT APPLICABLE | PASS | PASS | PASS | NOT TESTED | NOT APPLICABLE | NOT TESTED | NOT TESTED |
| macOS Intel (CI `macos-15-intel`) | PASS | PASS | PASS | PASS | PASS | NOT TESTED | NOT APPLICABLE | NOT TESTED | PASS | NOT TESTED | NOT TESTED | BLOCKED (no Intel hardware) | NOT TESTED | NOT TESTED |
| Linux (CI ubuntu, Py 3.10/3.12) | PASS | PASS | PASS | PASS | PASS | NOT TESTED | NOT APPLICABLE | NOT TESTED | PASS | NOT TESTED | NOT TESTED | NOT APPLICABLE | NOT TESTED | NOT TESTED |
| Windows (CI windows, Py 3.10/3.12) | PASS | PASS | PASS | PASS | PASS | NOT TESTED | NOT APPLICABLE | NOT TESTED | PASS | NOT TESTED | NOT TESTED | NOT APPLICABLE | NOT TESTED | NOT TESTED |

Notes
- Linux, Windows, macOS Intel cells: CI run 51122187087 (commit 0410edd) green incl. 70 tests, dogfood, wheel install. GitHub `macos-latest` (arm64) runners were not acquired (capacity) on 51039986414 and were still queued on 51122187087; the local macOS arm64 row covers that platform.
- Security PASS (macOS) = unit tests for symlink/traversal/rename/case/fencing/append-only events/receipt tamper plus `tests/test_stress.py`. Not an OS sandbox; advisory only.
- UI: CLI `status --table`; no web dashboard exists, so no browser QA applies.
- Upgrade PASS = legacy-DB schema migration test. Backup: SQLite file copy is untested as a procedure.
- Real-agent integration evidence: `evidence/integration/` (Claude Code PASS, Antigravity PASS, Factory Droid BLOCKED 402, Copilot not installed, MCP server not shipped). Dogfood: `evidence/dogfood-run.txt`.
