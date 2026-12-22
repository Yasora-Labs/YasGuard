# YasGuard Acceptance Matrix

Statuses: PASS / FAIL / BLOCKED / NOT TESTED / NOT APPLICABLE. Updated 2026-12-22 against the commit containing this file.
Unit tests are not user-journey tests; emulator is not device; browser is not native. Columns abbreviated:
Impl, Build, Inst(allation), Launch, Core, UI (CLI table output; no GUI/dashboard exists), A11y, Sec(urity/privacy), Reg(ression tests), Upg(rade), Bkp (backup/recovery), Phys(ical device), Indep(endent QA), Owner.

| Platform | Impl | Build | Inst | Launch | Core | UI | A11y | Sec | Reg | Upg | Bkp | Phys | Indep | Owner |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| macOS arm64 (Py 3.15, local) | PASS | PASS | PASS | PASS | PASS | PASS | NOT APPLICABLE | PASS | PASS | PASS | NOT TESTED | NOT APPLICABLE | NOT TESTED | NOT TESTED |
| macOS Intel (CI `macos-15-intel`) | PASS | see CI | see CI | see CI | see CI | NOT TESTED | NOT APPLICABLE | NOT TESTED | see CI | NOT TESTED | NOT TESTED | BLOCKED (no Intel hardware) | NOT TESTED | NOT TESTED |
| Linux (CI ubuntu, Py 3.10/3.12) | PASS | PASS | PASS | PASS | PASS | NOT TESTED | NOT APPLICABLE | NOT TESTED | PASS | NOT TESTED | NOT TESTED | NOT APPLICABLE | NOT TESTED | NOT TESTED |
| Windows (CI windows, Py 3.10/3.12) | PASS | PASS | PASS | PASS | PASS | NOT TESTED | NOT APPLICABLE | NOT TESTED | PASS | NOT TESTED | NOT TESTED | NOT APPLICABLE | NOT TESTED | NOT TESTED |

Notes
- "see CI": GitHub-hosted macOS runners failed to be acquired on run 51039986414 (capacity, not a test failure). Cell becomes PASS only when a CI run shows it green; the final report states the run id.
- Security PASS (macOS) = unit tests for symlink/traversal/rename/case/fencing/append-only events/receipt tamper plus `tests/test_stress.py`. Not an OS sandbox; advisory only.
- UI: CLI `status --table`; no web dashboard exists, so no browser QA applies.
- Upgrade PASS = legacy-DB schema migration test. Backup: SQLite file copy is untested as a procedure.
- Real-agent integration evidence: `evidence/integration/` (Claude Code PASS, Antigravity PASS, Factory Droid BLOCKED 402, Copilot not installed, MCP server not shipped). Dogfood: `evidence/dogfood-run.txt`.
