"""Cooperative, local task admission for independent coding agents."""
import argparse
import json
import re
import sqlite3
import subprocess
import sys
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


class Denied(Exception):
    """The requested transition is not permitted."""


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def scope(value):
    """Portable lexical path scope; deliberately conservative about case."""
    if not value or value.startswith(('/', '\\')) or '\\' in value or ':' in value:
        raise Denied('scope must be a repository-relative POSIX path')
    parts = value.rstrip('/').split('/')
    if any(p in ('', '.', '..') for p in parts) or any(ord(c) < 32 for c in value):
        raise Denied('invalid scope path')
    return '/'.join(parts).casefold()


def overlaps(a, b):
    return a == b or a.startswith(b + '/') or b.startswith(a + '/')


def identifier(value):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}', value):
        raise Denied('IDs must be 1-80 letters, digits, dots, underscores or hyphens')
    return value


def _decode_path(data: bytes) -> str:
    try:
        return data.decode('utf-8', errors='strict')
    except UnicodeDecodeError:
        raise Denied('malformed git status output: path is not valid UTF-8')


def _parse_git_status_z(output: bytes) -> list[str]:
    """Parse git status -z --porcelain=v1 output into changed paths.

    Rename entries emit the destination path first, then a second
    NUL-terminated source path. Both sides are audit-relevant, so a
    rename contributes both paths. Malformed or unexpected output
    raises Denied rather than silently passing (conservative).
    """
    paths = []
    i = 0
    n = len(output)

    while i < n:
        # Each entry starts with status bytes (XY) followed by a space
        if i + 3 > n:
            raise Denied('malformed git status output: truncated header')
        status = output[i:i+2]
        if output[i+2] != 0x20:  # space
            raise Denied('malformed git status output: missing separator')
        valid = {b'??', b' A', b' M', b' D', b' R', b' C', b'D ',
                 b'DD', b'AU', b'UD', b'UA', b'DU', b'AA', b'UU'}
        valid.update(bytes((x, y)) for x in b'MTARC' for y in b' MTD')
        if status not in valid:
            raise Denied('malformed or unsupported git status code')
        i += 3

        first_end = output.find(b'\x00', i)
        if first_end == -1:
            raise Denied('malformed git status output: unterminated path')
        first = _decode_path(output[i:first_end])
        i = first_end + 1

        if b'R' in status or b'C' in status:
            second_end = output.find(b'\x00', i)
            if second_end == -1:
                raise Denied('malformed git status output: unterminated rename source')
            second = _decode_path(output[i:second_end])
            i = second_end + 1
            # Both sides can lie outside the admitted scopes.
            paths.append(second)
            paths.append(first)
        else:
            paths.append(first)

    normalized = []
    for path in paths:
        # Reject paths outside the portable scope grammar instead of
        # interpreting a literal backslash in a POSIX filename as a separator.
        normalized.append(scope(path))
    return normalized


def _git_env():
    # GIT_OPTIONAL_LOCKS=0 keeps read-only Git commands from refreshing or
    # otherwise rewriting the index (verified: index bytes stay identical).
    # Ignore inherited Git repository/config overrides (e.g. GIT_INDEX_FILE).
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env['GIT_OPTIONAL_LOCKS'] = '0'
    return env


def _get_git_root(repo_path: Path) -> Path:
    """Get the top-level git directory for a repository path."""
    try:
        result = subprocess.run(
            ['git', 'rev-parse', '--show-toplevel'],
            cwd=repo_path,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            env=_git_env(),
        )
        if result.returncode != 0:
            raise Denied(f'not a git repository: {repo_path}')
        return Path(result.stdout.strip())
    except UnicodeDecodeError:
        raise Denied('malformed git root output')
    except subprocess.TimeoutExpired:
        raise Denied('git command timed out')
    except FileNotFoundError:
        raise Denied('git not found in PATH')
    except OSError as e:
        raise Denied(f'git error: {e}')


def _run_git_status_z(repo_path: Path) -> bytes:
    """Run git status -z and return raw output.

    Explicit flags bypass repository/user config that could suppress
    untracked files or hide submodule changes (status.submodulesummary,
    status.showUntrackedFiles), so unsupported submodule states remain
    visible to the audit instead of being silently skipped.
    """
    try:
        result = subprocess.run(
            ['git', '-c', 'core.fsmonitor=false', '-c', 'status.showUntrackedFiles=all',
             '-c', 'status.submoduleSummary=false',
             'status', '-z', '--porcelain=v1', '--untracked-files=all',
             '--ignore-submodules=none'],
            cwd=repo_path,
            capture_output=True,
            timeout=10,
            check=False,
            env=_git_env(),
        )
        if result.returncode != 0:
            stderr = result.stderr.decode('utf-8', errors='replace').strip()
            raise Denied(f'git status failed: {stderr}')
        return result.stdout
    except subprocess.TimeoutExpired:
        raise Denied('git status timed out')
    except FileNotFoundError:
        raise Denied('git not found in PATH')
    except OSError as e:
        raise Denied(f'git error: {e}')


class Guard:
    def __init__(self, path, read_only=False):
        if read_only:
            self.db = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro',
                                      uri=True, timeout=10, isolation_level=None)
        else:
            self.db = sqlite3.connect(path, timeout=10, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        if read_only:
            return
        self.db.execute('''CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY, owner TEXT NOT NULL, scopes TEXT NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('active','completed','abandoned')),
            created TEXT NOT NULL, updated TEXT NOT NULL, evidence TEXT NOT NULL)''')
        self.db.execute('''CREATE TABLE IF NOT EXISTS events (
            sequence INTEGER PRIMARY KEY, task TEXT NOT NULL, action TEXT NOT NULL,
            owner TEXT NOT NULL, time TEXT NOT NULL, detail TEXT NOT NULL)''')

    def close(self):
        self.db.close()

    @contextmanager
    def transaction(self):
        self.db.execute('BEGIN IMMEDIATE')
        try:
            yield
            self.db.execute('COMMIT')
        except BaseException:
            if self.db.in_transaction:
                self.db.execute('ROLLBACK')
            raise

    def event(self, task, action, owner, detail):
        self.db.execute('INSERT INTO events(task,action,owner,time,detail) VALUES (?,?,?,?,?)',
                        (task, action, owner, timestamp(), detail))

    def claim(self, task, owner, paths):
        task, owner = identifier(task), identifier(owner)
        paths = sorted(set(map(scope, paths)))
        if not paths:
            raise Denied('at least one scope required')
        with self.transaction():
            existing = self.db.execute('SELECT state FROM tasks WHERE id=?', (task,)).fetchone()
            if existing:
                raise Denied(f'task {task} already recorded ({existing["state"]}); use a new ID for a reviewed retry')
            for row in self.db.execute("SELECT id, owner, scopes FROM tasks WHERE state='active'"):
                for a in paths:
                    for b in json.loads(row['scopes']):
                        if overlaps(a, b):
                            raise Denied(f'{a} overlaps {b} held by {row["id"]} ({row["owner"]})')
            now = timestamp()
            self.db.execute('INSERT INTO tasks VALUES (?,?,?,?,?,?,?)',
                            (task, owner, json.dumps(paths), 'active', now, now, ''))
            self.event(task, 'claimed', owner, json.dumps(paths))
        return {'task': task, 'owner': owner, 'state': 'active', 'scopes': paths}

    def finish(self, task, owner, state, evidence):
        identifier(task)
        identifier(owner)
        if state not in ('completed', 'abandoned') or not evidence.strip() or len(evidence) > 4000:
            raise Denied('provide a nonempty evidence/reason string (max 4000 characters)')
        with self.transaction():
            row = self.db.execute('SELECT owner,state FROM tasks WHERE id=?', (task,)).fetchone()
            if not row or row['owner'] != owner or row['state'] != 'active':
                raise Denied('only the recorded owner of an active task may finish it')
            self.db.execute('UPDATE tasks SET state=?,updated=?,evidence=? WHERE id=?',
                            (state, timestamp(), evidence, task))
            self.event(task, state, owner, evidence)
        return {'task': task, 'state': state}

    def tasks(self):
        result = []
        for row in self.db.execute('SELECT * FROM tasks ORDER BY id'):
            item = dict(row)
            item['scopes'] = json.loads(item['scopes'])
            result.append(item)
        return result

    def history(self):
        return [dict(row) for row in self.db.execute('SELECT * FROM events ORDER BY sequence')]

    def audit(self, task, owner, repo_path):
        """Read-only advisory audit: compare Git working-tree changes against admitted scopes.

        Returns {'allowed': [...], 'outside': [...], 'task': task, 'owner': owner,
                 'scope_match': bool, 'repo_root': str}.
        The CLI exits 1 when any changed path lies outside admitted scopes.
        """
        task, owner = identifier(task), identifier(owner)

        repo_path = Path(repo_path)
        if not repo_path.is_dir():
            raise Denied(f'not a directory: {repo_path}')

        # Resolve to actual top-level git root
        root = _get_git_root(repo_path)
        # Require the supplied path to be its actual top-level root
        if repo_path.resolve() != root.resolve():
            raise Denied(f'{repo_path} is not the top-level git root (root is {root})')

        # Task must be active with matching recorded owner
        row = self.db.execute('SELECT owner, state, scopes FROM tasks WHERE id=?', (task,)).fetchone()
        if not row:
            raise Denied(f'task {task} is not recorded')
        if row['state'] != 'active':
            raise Denied(f'task {task} is {row["state"]}, not active')
        if row['owner'] != owner:
            raise Denied(f'owner mismatch for task {task}: recorded owner is {row["owner"]}')

        scopes = json.loads(row['scopes'])

        # Read git status machine-readable
        raw = _run_git_status_z(root)
        changed_paths = _parse_git_status_z(raw)

        allowed = []
        outside = []
        for path in changed_paths:
            matched = False
            for s in scopes:
                if _contained(path, s):
                    matched = True
                    break
            if matched:
                allowed.append(path)
            else:
                outside.append(path)

        scope_match = len(outside) == 0

        return {
            'task': task,
            'owner': owner,
            'repo_root': str(root),
            'scopes': scopes,
            'allowed': sorted(set(allowed)),
            'outside': sorted(set(outside)),
            'scope_match': scope_match,
        }


def _contained(path, scope_path):
    """Segment-aware containment: parent scope covers child path, not vice versa."""
    path = path.rstrip('/')
    scope_path = scope_path.rstrip('/')
    return path == scope_path or path.startswith(scope_path + '/')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', default='.agentguard/state.sqlite3')
    commands = parser.add_subparsers(dest='command', required=True)
    claim = commands.add_parser('claim')
    claim.add_argument('task')
    claim.add_argument('--owner', required=True)
    claim.add_argument('--scope', action='append', required=True)
    for name in ('complete', 'abandon'):
        cmd = commands.add_parser(name)
        cmd.add_argument('task')
        cmd.add_argument('--owner', required=True)
        cmd.add_argument('--evidence' if name == 'complete' else '--reason', required=True)
    audit = commands.add_parser('audit')
    audit.add_argument('task')
    audit.add_argument('--owner', required=True)
    audit.add_argument('--repo', required=True)
    commands.add_parser('status')
    commands.add_parser('history')
    args = parser.parse_args(argv)
    guard = None
    try:
        if args.command != 'audit':
            Path(args.db).parent.mkdir(parents=True, exist_ok=True)
        guard = Guard(args.db, read_only=args.command == 'audit')
        if args.command == 'claim':
            result = guard.claim(args.task, args.owner, args.scope)
        elif args.command == 'complete':
            result = guard.finish(args.task, args.owner, 'completed', args.evidence)
        elif args.command == 'abandon':
            result = guard.finish(args.task, args.owner, 'abandoned', args.reason)
        elif args.command == 'audit':
            result = guard.audit(args.task, args.owner, args.repo)
            if not result['scope_match']:
                # Advisory check fails (nonzero) when undeclared changes exist.
                print(json.dumps(result, indent=2))
                return 1
        else:
            result = guard.tasks() if args.command == 'status' else guard.history()
        print(json.dumps(result, indent=2))
        return 0
    except (Denied, sqlite3.Error, OSError) as exc:
        print(f'AgentGuard: {exc}', file=sys.stderr)
        return 2
    finally:
        if guard:
            guard.close()


if __name__ == '__main__':
    sys.exit(main())
