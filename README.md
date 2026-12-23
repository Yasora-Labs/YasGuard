<p align="center"><img src="assets/icon.svg" width="96" alt="YasGuard logo"></p>

# YasGuard

**Keep AI coding agents out of each other's way.** A small local ledger for developers who run several coding agents on one repository: each agent claims a task and the files it may touch before editing, overlapping work is refused, and a review trail remains. A command-line tool and an MCP server for macOS, Linux and Windows. Alpha: no public release yet.

A Yasora Labs product (formerly `yasora-agentguard`). It is advisory coordination between cooperating agents, **not** a sandbox, process isolator or authentication system.

### [⭐ Star this project](https://github.com/Yasora-Labs/YasGuard) · [Issues](https://github.com/Yasora-Labs/YasGuard/issues/new) · Releases: none yet, install from source below

Independent tasks run side by side. Two agents asking for the same files, or the same task twice, are stopped at the claim. Before a commit, `audit` compares what changed in Git with what the task was allowed to touch.

<img src="docs/screenshots/terminal-claim-macos.png" width="740" alt="Terminal: alice claims src/ui; bob's claim on a file inside it is refused with exit code 2">

<img src="docs/screenshots/terminal-audit-macos.png" width="740" alt="Terminal: an audit lists two changed files outside the task's scope, then the status table of active tasks">

*Real output of the `yasguard` command in the macOS Terminal, in a throw-away demo repository with made-up names.*

## Features

- Claim a task with its file or directory scopes; overlapping scopes and duplicate tasks are refused (exit code 2).
- Leases with `heartbeat`, `renew` and `reclaim`; a fencing token rises on every reclaim and stale writers are rejected.
- Task `depends_on`, structured `handover`, an independent `review` gate (`--requires-review`) and checksummed `test-receipt`s.
- `audit`: compares the Git working tree or a committed diff (renames and symlinks included) with the task's scopes; exits 1 when something is outside.
- `release`, `abandon`, `status` (also `--table`, with STALE marking expired leases), `history`, `check` (integrity) and `backup`.
- One shared ledger for many Git worktrees (use an absolute `--db`); an append-only event history.
- `yasguard-mcp`: a stdio MCP server with five tools (status, claim, heartbeat, audit, complete).

## Platform status

| Ready | In development | Open |
|---|---|---|
| Command line and MCP server, runnable alpha baseline (91 tests pass on macOS) | Linux and Windows: tested in CI, but the latest CI run fails in the upgrade-check step | Packaged releases, any graphical app |

## Install

No release exists, so install from a checkout. Needs Python 3.10 or newer and Git; nothing else.

```sh
git clone https://github.com/Yasora-Labs/YasGuard && cd YasGuard
python3 -m venv .venv && .venv/bin/pip install --no-deps .
.venv/bin/yasguard --help
```

| Platform | How | Tested |
|---|---|---|
| macOS | as above, or `python3 agentguard.py ...` | Full test suite on Apple silicon; real runs with Claude Code and Antigravity (see the integration matrix) |
| Linux, Windows | as above | CI matrix (Ubuntu, Windows, macOS Intel, Python 3.10 and 3.12); latest run red, see Platform status |

Quick use, with every agent pointed at the same ledger:

```sh
yasguard --db /abs/ledger.sqlite3 claim ui --owner alice --scope src/ui --repo . --lease-seconds 600
yasguard --db /abs/ledger.sqlite3 audit ui --owner alice --repo .      # before every commit
yasguard --db /abs/ledger.sqlite3 complete ui --owner alice --evidence "tests ok" --fencing-token 1
```

Text for your `AGENTS.md` or `CLAUDE.md`: "Before editing, run `yasguard claim`; if it exits 2, stop and report. Run `yasguard audit` before every commit. Never edit outside your scope." MCP config: `{"mcpServers":{"yasguard":{"command":"yasguard-mcp","args":["--db","/abs/ledger.sqlite3"]}}}`.

## Privacy

Everything stays in a local SQLite file you choose and in your Git repository. There is no server, account, telemetry or network access. Owner names are labels, not secrets; never put credentials in evidence text.

## Limits

Lexical, repository-relative path matching; all agents must cooperate; evidence and test receipts are written by the caller and are not verified; no distributed locking; no tamper-proof audit. Details: [docs/SECURITY_TEST_MAP.md](docs/SECURITY_TEST_MAP.md), [docs/INTEGRATION_MATRIX.md](docs/INTEGRATION_MATRIX.md), [docs/ACCEPTANCE_MATRIX.md](docs/ACCEPTANCE_MATRIX.md).

## Tools and technologies

- Python 3.10+ standard library only (`sqlite3`, `subprocess`, `argparse`, `hashlib`), local `git`; packaged with setuptools (`yasguard`, `yasguard-mcp`); no dependencies.
- SQLite `BEGIN IMMEDIATE` for claims across processes; triggers keep the event table append-only.
- Tests: `unittest`, 91 tests including multi-process stress and MCP tests; GitHub Actions on Ubuntu, Windows and macOS.
- Development: human-led, with AI-assisted engineering and agent-based testing; provenance in [evidence/README.md](evidence/README.md).

## Build and test

```sh
python3 -m unittest discover -s tests -v
python3 scripts/dogfood.py      # three worktrees, one ledger: conflict, crash, review
```

## License

[MIT](LICENSE).
