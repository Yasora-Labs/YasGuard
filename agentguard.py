"""Cooperative, local task admission for independent coding agents."""
import argparse
import hashlib
import hmac
import json
import math
import os
import posixpath
import re
import sqlite3
import subprocess
import sys
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path


class Denied(Exception):
    """The requested transition is not permitted."""


def _now_dt():
    return datetime.now(timezone.utc)


def _format_ts(dt):
    return dt.isoformat(timespec='microseconds')


def _parse_ts(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def timestamp():
    return _format_ts(_now_dt())


def _is_lease_expired(lease_expires_at, now_dt=None):
    if not lease_expires_at:
        return False
    return (now_dt or _now_dt()) >= _parse_ts(lease_expires_at)


_WIN_RESERVED = frozenset(
    {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1, 10)), *(f'LPT{i}' for i in range(1, 10))}
)


def scope(value):
    """Portable lexical path scope; deliberately conservative about case."""
    if not value or value.startswith(('/', '\\')) or '\\' in value or ':' in value:
        raise Denied('scope must be a repository-relative POSIX path')
    value = unicodedata.normalize('NFC', value)
    parts = value.rstrip('/').split('/')
    for p in parts:
        if p in ('', '.', '..') or p.endswith(('.', ' ')):
            raise Denied('invalid scope path')
        if p.split('.', 1)[0].upper() in _WIN_RESERVED:
            raise Denied('invalid scope path')
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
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


def _parse_git_status_z_entries(output: bytes) -> list[tuple[bytes, str]]:
    """Parse git status -z --porcelain=v1 output into (status, raw_path) pairs.

    Rename/copy entries emit the destination path first, then a second
    NUL-terminated source path. Both sides are audit-relevant, so both
    contribute paths. Malformed or unexpected output raises Denied.
    """
    valid = {b'??', b' A', b' M', b' D', b' R', b' C', b' T', b'D ',
             b'DD', b'AU', b'UD', b'UA', b'DU', b'AA', b'UU'}
    valid.update(bytes((x, y)) for x in b'MTARC' for y in b' MTDT')
    entries = []
    i = 0
    n = len(output)

    while i < n:
        if i + 3 > n:
            raise Denied('malformed git status output: truncated header')
        status = output[i:i + 2]
        if output[i + 2] != 0x20:  # space
            raise Denied('malformed git status output: missing separator')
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
            entries.append((status, second))
            entries.append((status, first))
        else:
            entries.append((status, first))

    for _, path in entries:
        # Reject paths outside the portable scope grammar instead of
        # interpreting a literal backslash in a POSIX filename as a separator.
        scope(path)
    return entries


def _parse_git_status_z(output: bytes) -> list[str]:
    """Parse git status -z --porcelain=v1 output into normalized changed paths."""
    return [scope(path) for _, path in _parse_git_status_z_entries(output)]


def _git_env():
    # GIT_OPTIONAL_LOCKS=0 keeps read-only Git commands from refreshing or
    # otherwise rewriting the index (verified: index bytes stay identical).
    # Ignore inherited Git repository/config overrides (e.g. GIT_INDEX_FILE).
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env['GIT_OPTIONAL_LOCKS'] = '0'
    return env


def _run_git(args: list[str], cwd: Path, *, text: bool = False) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            ['git', '-c', 'core.fsmonitor=false', *args],
            cwd=cwd,
            capture_output=True,
            text=text,
            timeout=10,
            check=False,
            env=_git_env(),
        )
    except subprocess.TimeoutExpired:
        raise Denied('git command timed out')
    except FileNotFoundError:
        raise Denied('git not found in PATH')
    except OSError as e:
        raise Denied(f'git error: {e}')


def _get_git_root(repo_path: Path) -> Path:
    """Get the top-level git directory for a repository path."""
    result = _run_git(['rev-parse', '--show-toplevel'], repo_path, text=True)
    if result.returncode != 0:
        raise Denied(f'not a git repository: {repo_path}')
    return Path(result.stdout.strip())


def _resolve_repo_identity(repo_path: Path) -> dict[str, str]:
    """Resolve canonical repo_root, worktree_path, and branch for a Git path."""
    if not repo_path.is_dir():
        raise Denied(f'not a directory: {repo_path}')
    worktree_root = _get_git_root(repo_path).resolve()

    common_res = _run_git(['rev-parse', '--git-common-dir'], worktree_root, text=True)
    if common_res.returncode != 0:
        raise Denied(f'failed to resolve git common dir: {common_res.stderr.strip()}')
    common_dir = Path(common_res.stdout.strip())
    if not common_dir.is_absolute():
        common_dir = (worktree_root / common_dir).resolve()
    else:
        common_dir = common_dir.resolve()
    repo_root = common_dir.parent if common_dir.name == '.git' else common_dir

    branch_res = _run_git(['rev-parse', '--abbrev-ref', 'HEAD'], worktree_root, text=True)
    branch = branch_res.stdout.strip() if branch_res.returncode == 0 else ''

    return {
        'repo_root': str(repo_root),
        'worktree_path': str(worktree_root),
        'branch': branch,
    }


def _run_git_status_z(repo_path: Path) -> bytes:
    """Run git status -z and return raw output."""
    result = _run_git(
        ['-c', 'status.showUntrackedFiles=all',
         '-c', 'status.submoduleSummary=false',
         'status', '-z', '--porcelain=v1', '--untracked-files=all',
         '--ignore-submodules=none'],
        repo_path,
        text=False,
    )
    if result.returncode != 0:
        stderr = result.stderr.decode('utf-8', errors='replace').strip()
        raise Denied(f'git status failed: {stderr}')
    return result.stdout


def _validate_diff_range(diff_range: str) -> str:
    if not diff_range or diff_range.startswith('-'):
        raise Denied('invalid diff range')
    if any(ch.isspace() or ord(ch) < 32 for ch in diff_range):
        raise Denied('invalid diff range')
    return diff_range


def _run_git_diff_raw_z(repo_path: Path, diff_range: str) -> bytes:
    """Run git diff --raw -z -M --no-ext-diff <diff_range>."""
    diff_range = _validate_diff_range(diff_range)
    result = _run_git(
        ['diff', '--raw', '-z', '-M', '--no-ext-diff', diff_range, '--'],
        repo_path,
        text=False,
    )
    if result.returncode != 0:
        stderr = result.stderr.decode('utf-8', errors='replace').strip()
        raise Denied(f'git diff failed: {stderr}')
    return result.stdout


def _parse_git_diff_raw_z(output: bytes) -> list[tuple[str, str, str]]:
    """Parse git diff --raw -z output into (path, new_mode, new_sha) tuples."""
    entries = []
    i = 0
    n = len(output)

    while i < n:
        if output[i:i + 1] != b':':
            raise Denied('malformed git diff output: missing entry prefix')
        header_end = output.find(b'\x00', i)
        if header_end == -1:
            raise Denied('malformed git diff output: unterminated header')
        header = _decode_path(output[i + 1:header_end])
        i = header_end + 1

        parts = header.split(' ')
        if len(parts) < 5:
            raise Denied('malformed git diff output: truncated header')
        new_mode = parts[1]
        new_sha = parts[3]
        status = parts[4]

        first_end = output.find(b'\x00', i)
        if first_end == -1:
            raise Denied('malformed git diff output: unterminated path')
        first_path = _decode_path(output[i:first_end])
        i = first_end + 1

        if status.startswith(('R', 'C')):
            second_end = output.find(b'\x00', i)
            if second_end == -1:
                raise Denied('malformed git diff output: unterminated rename target')
            second_path = _decode_path(output[i:second_end])
            i = second_end + 1
            if status.startswith('R'):
                entries.append((first_path, '000000', '0' * 40))
            entries.append((second_path, new_mode, new_sha))
        else:
            entries.append((first_path, new_mode, new_sha))

    for path, _, _ in entries:
        scope(path)
    return entries


def _symlink_target_in_scope(link_rel_path: str, target: str, scopes: list[str]) -> bool:
    """Lexically verify a symlink target stays within repo root and admitted scopes."""
    if not target or target.startswith(('/', '\\')) or ':' in target:
        return False
    link_dir = posixpath.dirname(link_rel_path.replace('\\', '/').rstrip('/'))
    joined = posixpath.normpath(posixpath.join(link_dir, target.replace('\\', '/')))
    if joined in ('', '.', '..') or joined.startswith('../') or joined.startswith('/'):
        return False
    folded = unicodedata.normalize('NFC', joined).casefold()
    return any(_contained(folded, s) for s in scopes)


def _disk_path_symlink_safe(root: Path, raw_rel_path: str, scopes: list[str]) -> bool:
    """Check whether a working-tree path or its ancestors escape scopes via symlinks."""
    rel_clean = raw_rel_path.replace('\\', '/').rstrip('/')
    parts = [p for p in rel_clean.split('/') if p]
    cur = root
    for idx, part in enumerate(parts):
        cur = cur / part
        if cur.is_symlink():
            try:
                target = os.readlink(cur)
            except OSError:
                return False
            sub_rel = '/'.join(parts[:idx + 1])
            if not _symlink_target_in_scope(sub_rel, target, scopes):
                return False
            try:
                resolved = cur.resolve(strict=False)
                rel_resolved = resolved.relative_to(root.resolve())
            except (OSError, ValueError):
                return False
            folded = unicodedata.normalize('NFC', rel_resolved.as_posix()).casefold()
            if not any(_contained(folded, s) for s in scopes):
                return False
    return True


def _receipt_checksum(receipt: dict) -> str:
    canonical = json.dumps(receipt, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(canonical).hexdigest()


class Guard:
    def __init__(self, path):
        existed = path != ':memory:' and Path(path).exists()
        self.db = sqlite3.connect(path, timeout=10, isolation_level=None)
        if not existed and path != ':memory:' and os.name == 'posix':
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        self.db.row_factory = sqlite3.Row
        try:
            self._init_schema()
        except BaseException:
            self.db.close()  # release the file handle (Windows cannot delete open files)
            raise

    def _init_schema(self):
        self.db.execute('PRAGMA trusted_schema=OFF')
        self.db.execute('''CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY, owner TEXT NOT NULL, scopes TEXT NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('active','completed','abandoned')),
            created TEXT NOT NULL, updated TEXT NOT NULL, evidence TEXT NOT NULL,
            repo_root TEXT NOT NULL DEFAULT '',
            worktree_path TEXT NOT NULL DEFAULT '',
            branch TEXT NOT NULL DEFAULT '',
            lease_expires_at TEXT NOT NULL DEFAULT '',
            last_heartbeat TEXT NOT NULL DEFAULT '',
            fencing_token INTEGER NOT NULL DEFAULT 1,
            depends_on TEXT NOT NULL DEFAULT '[]',
            requires_review INTEGER NOT NULL DEFAULT 0,
            review_status TEXT NOT NULL DEFAULT '',
            reviewer TEXT NOT NULL DEFAULT '')''')
        self.db.execute('''CREATE TABLE IF NOT EXISTS events (
            sequence INTEGER PRIMARY KEY, task TEXT NOT NULL, action TEXT NOT NULL,
            owner TEXT NOT NULL, time TEXT NOT NULL, detail TEXT NOT NULL,
            fencing_token INTEGER NOT NULL DEFAULT 0,
            checksum TEXT NOT NULL DEFAULT '')''')
        self.db.execute('''CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY, value INTEGER NOT NULL)''')

        task_cols = {row['name'] for row in self.db.execute('PRAGMA table_info(tasks)')}
        for col, ddl in (
            ('repo_root', "TEXT NOT NULL DEFAULT ''"),
            ('worktree_path', "TEXT NOT NULL DEFAULT ''"),
            ('branch', "TEXT NOT NULL DEFAULT ''"),
            ('lease_expires_at', "TEXT NOT NULL DEFAULT ''"),
            ('last_heartbeat', "TEXT NOT NULL DEFAULT ''"),
            ('fencing_token', 'INTEGER NOT NULL DEFAULT 1'),
            ('depends_on', "TEXT NOT NULL DEFAULT '[]'"),
            ('requires_review', 'INTEGER NOT NULL DEFAULT 0'),
            ('review_status', "TEXT NOT NULL DEFAULT ''"),
            ('reviewer', "TEXT NOT NULL DEFAULT ''"),
        ):
            if col not in task_cols:
                self.db.execute(f'ALTER TABLE tasks ADD COLUMN {col} {ddl}')

        event_cols = {row['name'] for row in self.db.execute('PRAGMA table_info(events)')}
        for col, ddl in (
            ('fencing_token', 'INTEGER NOT NULL DEFAULT 0'),
            ('checksum', "TEXT NOT NULL DEFAULT ''"),
        ):
            if col not in event_cols:
                self.db.execute(f'ALTER TABLE events ADD COLUMN {col} {ddl}')

        self.db.execute('''CREATE TRIGGER IF NOT EXISTS events_no_update
            BEFORE UPDATE ON events
            BEGIN SELECT RAISE(ABORT, 'events table is append-only'); END''')
        self.db.execute('''CREATE TRIGGER IF NOT EXISTS events_no_delete
            BEFORE DELETE ON events
            BEGIN SELECT RAISE(ABORT, 'events table is append-only'); END''')
        self.db.execute(
            "INSERT OR IGNORE INTO meta(key, value) VALUES ('fencing_token', "
            "COALESCE((SELECT MAX(fencing_token) FROM tasks), 0))"
        )
        self.db.execute('PRAGMA user_version=1')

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

    def _next_fencing_token(self) -> int:
        row = self.db.execute("SELECT value FROM meta WHERE key='fencing_token'").fetchone()
        next_token = (row['value'] if row else 0) + 1
        self.db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('fencing_token', ?)", (next_token,))
        return next_token

    def event(self, task, action, owner, detail, *, fencing_token=0, checksum=''):
        cur = self.db.execute(
            'INSERT INTO events(task,action,owner,time,detail,fencing_token,checksum) VALUES (?,?,?,?,?,?,?)',
            (task, action, owner, timestamp(), detail, int(fencing_token), checksum),
        )
        return cur.lastrowid

    def _require_active_owned(self, task, owner, *, fencing_token=None, check_expiry=False):
        row = self.db.execute('SELECT * FROM tasks WHERE id=?', (task,)).fetchone()
        if not row or row['owner'] != owner or row['state'] != 'active':
            raise Denied('only the recorded owner of an active task may perform this action')
        if fencing_token is not None and int(fencing_token) != row['fencing_token']:
            raise Denied(f'stale fencing token {fencing_token}; current is {row["fencing_token"]}')
        if check_expiry and _is_lease_expired(row['lease_expires_at']):
            raise Denied('lease has expired; stale reclaim required')
        return row

    def claim(self, task, owner, paths, *, repo_root='', worktree_path='', branch='',
              repo_path=None, lease_seconds=None, depends_on=None, requires_review=False):
        task, owner = identifier(task), identifier(owner)
        paths = sorted(set(map(scope, paths)))
        if not paths:
            raise Denied('at least one scope required')
        deps = sorted({identifier(d) for d in (depends_on or ())})
        if task in deps:
            raise Denied(f'task {task} cannot depend on itself')
        if lease_seconds is not None:
            if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, (int, float)) or not math.isfinite(lease_seconds) or lease_seconds <= 0:
                raise Denied('lease_seconds must be positive')
        if repo_path is not None:
            ident = _resolve_repo_identity(Path(repo_path))
            repo_root = repo_root or ident['repo_root']
            worktree_path = worktree_path or ident['worktree_path']
            branch = branch or ident['branch']
        if repo_root and not worktree_path:
            worktree_path = repo_root

        req_review = 1 if requires_review else 0
        init_review_status = 'pending' if req_review else ''

        with self.transaction():
            existing = self.db.execute('SELECT state FROM tasks WHERE id=?', (task,)).fetchone()
            if existing:
                raise Denied(f'task {task} already recorded ({existing["state"]}); use a new ID for a reviewed retry')
            for dep in deps:
                dep_row = self.db.execute(
                    'SELECT id, state, requires_review, review_status FROM tasks WHERE id=?', (dep,)
                ).fetchone()
                if not dep_row:
                    raise Denied(f'dependency task {dep} is not recorded')
                if dep_row['state'] != 'completed':
                    raise Denied(f'dependency task {dep} is {dep_row["state"]}, must be completed')
                if dep_row['requires_review'] and dep_row['review_status'] != 'accepted':
                    raise Denied(
                        f'dependency task {dep} requires independent review acceptance '
                        f'(current status: {dep_row["review_status"] or "pending"})'
                    )
            for row in self.db.execute("SELECT id, owner, scopes, repo_root FROM tasks WHERE state='active'"):
                if repo_root and row['repo_root'] and row['repo_root'] != repo_root:
                    continue
                for a in paths:
                    for b in json.loads(row['scopes']):
                        if overlaps(a, b):
                            raise Denied(f'{a} overlaps {b} held by {row["id"]} ({row["owner"]})')
            now_dt = _now_dt()
            now = _format_ts(now_dt)
            expires = _format_ts(now_dt + timedelta(seconds=lease_seconds)) if lease_seconds is not None else ''
            token = self._next_fencing_token()
            self.db.execute(
                'INSERT INTO tasks(id,owner,scopes,state,created,updated,evidence,'
                'repo_root,worktree_path,branch,lease_expires_at,last_heartbeat,fencing_token,'
                'depends_on,requires_review,review_status,reviewer) '
                'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (task, owner, json.dumps(paths), 'active', now, now, '',
                 repo_root, worktree_path, branch, expires, now, token,
                 json.dumps(deps), req_review, init_review_status, ''),
            )
            self.event(task, 'claimed', owner, json.dumps(paths), fencing_token=token)
        return {
            'task': task, 'owner': owner, 'state': 'active', 'scopes': paths,
            'repo_root': repo_root, 'worktree_path': worktree_path, 'branch': branch,
            'lease_expires_at': expires, 'last_heartbeat': now, 'fencing_token': token,
            'depends_on': deps, 'requires_review': bool(req_review),
            'review_status': init_review_status, 'reviewer': '',
        }

    def heartbeat(self, task, owner, *, fencing_token=None):
        task, owner = identifier(task), identifier(owner)
        with self.transaction():
            row = self._require_active_owned(task, owner, fencing_token=fencing_token, check_expiry=True)
            now = timestamp()
            self.db.execute('UPDATE tasks SET last_heartbeat=?, updated=? WHERE id=?', (now, now, task))
            self.event(task, 'heartbeat', owner, json.dumps({'last_heartbeat': now}),
                       fencing_token=row['fencing_token'])
        return {
            'task': task, 'owner': owner, 'last_heartbeat': now,
            'lease_expires_at': row['lease_expires_at'], 'fencing_token': row['fencing_token'],
        }

    def renew(self, task, owner, lease_seconds, *, fencing_token=None):
        task, owner = identifier(task), identifier(owner)
        if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, (int, float)) or not math.isfinite(lease_seconds) or lease_seconds <= 0:
            raise Denied('lease_seconds must be positive')
        with self.transaction():
            row = self._require_active_owned(task, owner, fencing_token=fencing_token, check_expiry=True)
            now_dt = _now_dt()
            now = _format_ts(now_dt)
            expires = _format_ts(now_dt + timedelta(seconds=lease_seconds))
            self.db.execute(
                'UPDATE tasks SET lease_expires_at=?, last_heartbeat=?, updated=? WHERE id=?',
                (expires, now, now, task),
            )
            self.event(task, 'renew', owner, json.dumps({'lease_expires_at': expires}),
                       fencing_token=row['fencing_token'])
        return {
            'task': task, 'owner': owner, 'lease_expires_at': expires,
            'last_heartbeat': now, 'fencing_token': row['fencing_token'],
        }

    def reclaim(self, task, new_owner, *, lease_seconds=None, reason='stale lease reclaim',
                repo_root=None, worktree_path=None, branch=None, repo_path=None):
        task, new_owner = identifier(task), identifier(new_owner)
        if not reason or not reason.strip() or len(reason) > 4000:
            raise Denied('provide a nonempty reason string (max 4000 characters)')
        if lease_seconds is not None:
            if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, (int, float)) or not math.isfinite(lease_seconds) or lease_seconds <= 0:
                raise Denied('lease_seconds must be positive')
        if repo_path is not None:
            ident = _resolve_repo_identity(Path(repo_path))
            repo_root = repo_root if repo_root is not None else ident['repo_root']
            worktree_path = worktree_path if worktree_path is not None else ident['worktree_path']
            branch = branch if branch is not None else ident['branch']

        with self.transaction():
            row = self.db.execute('SELECT * FROM tasks WHERE id=?', (task,)).fetchone()
            if not row or row['state'] != 'active':
                raise Denied(f'task {task} is not active')
            if not row['lease_expires_at']:
                raise Denied(f'task {task} has no lease expiration; active writer cannot be auto-released')
            now_dt = _now_dt()
            if not _is_lease_expired(row['lease_expires_at'], now_dt):
                raise Denied(f'lease for task {task} is still active until {row["lease_expires_at"]}')
            new_token = self._next_fencing_token()
            now = _format_ts(now_dt)
            new_expires = _format_ts(now_dt + timedelta(seconds=lease_seconds)) if lease_seconds is not None else ''
            upd_repo = row['repo_root'] if repo_root is None else repo_root
            upd_wt = row['worktree_path'] if worktree_path is None else worktree_path
            upd_branch = row['branch'] if branch is None else branch
            self.db.execute(
                'UPDATE tasks SET owner=?, updated=?, last_heartbeat=?, lease_expires_at=?, '
                'fencing_token=?, repo_root=?, worktree_path=?, branch=? WHERE id=?',
                (new_owner, now, now, new_expires, new_token, upd_repo, upd_wt, upd_branch, task),
            )
            detail = json.dumps({
                'previous_owner': row['owner'],
                'previous_token': row['fencing_token'],
                'new_token': new_token,
                'expired_at': row['lease_expires_at'],
                'reason': reason,
            }, sort_keys=True)
            self.event(task, 'stale-reclaim', new_owner, detail, fencing_token=new_token)
        return {
            'task': task, 'owner': new_owner, 'previous_owner': row['owner'],
            'state': 'active', 'fencing_token': new_token, 'lease_expires_at': new_expires,
            'scopes': json.loads(row['scopes']),
        }

    def release(self, task, owner, reason, *, fencing_token=None):
        task, owner = identifier(task), identifier(owner)
        if not reason or not reason.strip() or len(reason) > 4000:
            raise Denied('provide a nonempty reason string (max 4000 characters)')
        with self.transaction():
            row = self._require_active_owned(task, owner, fencing_token=fencing_token, check_expiry=False)
            self.db.execute(
                'UPDATE tasks SET state=?, updated=?, evidence=? WHERE id=?',
                ('abandoned', timestamp(), reason, task),
            )
            self.event(task, 'release', owner, reason, fencing_token=row['fencing_token'])
        return {'task': task, 'state': 'abandoned', 'fencing_token': row['fencing_token']}

    def finish(self, task, owner, state, evidence, *, fencing_token=None):
        task, owner = identifier(task), identifier(owner)
        if state not in ('completed', 'abandoned') or not evidence.strip() or len(evidence) > 4000:
            raise Denied('provide a nonempty evidence/reason string (max 4000 characters)')
        with self.transaction():
            row = self._require_active_owned(task, owner, fencing_token=fencing_token, check_expiry=False)
            self.db.execute(
                'UPDATE tasks SET state=?,updated=?,evidence=? WHERE id=?',
                (state, timestamp(), evidence, task),
            )
            self.event(task, state, owner, evidence, fencing_token=row['fencing_token'])
        return {'task': task, 'state': state, 'fencing_token': row['fencing_token']}

    def record_test_receipt(self, task, owner, command, exit_code, output_summary, *,
                            fencing_token=None, passed=None, metadata=None):
        task, owner = identifier(task), identifier(owner)
        if not command or not command.strip() or len(command) > 4000:
            raise Denied('provide a nonempty test command (max 4000 characters)')
        if not output_summary or not output_summary.strip() or len(output_summary) > 4000:
            raise Denied('provide a nonempty output_summary (max 4000 characters)')
        with self.transaction():
            row = self._require_active_owned(task, owner, fencing_token=fencing_token, check_expiry=True)
            receipt = {
                'task': task,
                'owner': owner,
                'fencing_token': row['fencing_token'],
                'command': command,
                'exit_code': int(exit_code),
                'passed': (int(exit_code) == 0) if passed is None else bool(passed),
                'output_summary': output_summary,
                'recorded_at': timestamp(),
            }
            if metadata is not None:
                receipt['metadata'] = metadata
            checksum = _receipt_checksum(receipt)
            seq = self.event(
                task, 'test-receipt', owner,
                json.dumps(receipt, sort_keys=True),
                fencing_token=row['fencing_token'],
                checksum=checksum,
            )
        return {
            'sequence': seq, 'task': task, 'owner': owner,
            'fencing_token': row['fencing_token'], 'checksum': checksum, 'receipt': receipt,
        }

    def verify_test_receipt(self, sequence):
        row = self.db.execute(
            "SELECT * FROM events WHERE sequence=? AND action='test-receipt'", (int(sequence),)
        ).fetchone()
        if not row:
            raise Denied(f'test-receipt event {sequence} not found')
        try:
            receipt = json.loads(row['detail'])
        except json.JSONDecodeError as exc:
            raise Denied(f'corrupt test-receipt JSON at sequence {sequence}: {exc}')
        if not isinstance(receipt, dict):
            raise Denied(f'corrupt test-receipt payload at sequence {sequence}: expected object')
        expected = _receipt_checksum(receipt)
        valid = bool(row['checksum']) and hmac.compare_digest(row['checksum'], expected)
        return {
            'sequence': row['sequence'], 'task': row['task'], 'owner': row['owner'],
            'valid': valid, 'checksum': row['checksum'], 'expected_checksum': expected,
            'receipt': receipt,
        }

    def handover(self, task, from_owner, to_owner, summary, *, commit_sha='',
                 scope_paths=None, test_receipt_seq=None, fencing_token=None):
        """Record an append-only structured agent handover event."""
        task = identifier(task)
        from_owner = identifier(from_owner)
        to_owner = identifier(to_owner)
        if not summary or not summary.strip() or len(summary) > 4000:
            raise Denied('provide a nonempty handover summary (max 4000 characters)')
        if commit_sha and not re.fullmatch(r'[0-9a-fA-F]{7,64}', commit_sha):
            raise Denied('commit_sha must be 7-64 hexadecimal characters')

        with self.transaction():
            row = self._require_active_owned(task, from_owner, fencing_token=fencing_token, check_expiry=True)
            task_scopes = json.loads(row['scopes'])
            if scope_paths:
                resolved_scopes = sorted(set(map(scope, scope_paths)))
                for s in resolved_scopes:
                    if not any(_contained(s, ts) for ts in task_scopes):
                        raise Denied(f'handover scope {s} is outside task admitted scopes')
            else:
                resolved_scopes = task_scopes

            receipt_ref = None
            if test_receipt_seq is not None:
                rec = self.db.execute(
                    "SELECT sequence, task, checksum, detail FROM events WHERE sequence=? AND action='test-receipt'",
                    (int(test_receipt_seq),),
                ).fetchone()
                if not rec or rec['task'] != task:
                    raise Denied(f'test-receipt {test_receipt_seq} not found for task {task}')
                try:
                    rec_data = json.loads(rec['detail'])
                except json.JSONDecodeError as exc:
                    raise Denied(f'corrupt test-receipt JSON at sequence {test_receipt_seq}: {exc}')
                if not rec['checksum'] or not hmac.compare_digest(rec['checksum'], _receipt_checksum(rec_data)):
                    raise Denied(f'test-receipt {test_receipt_seq} failed checksum verification')
                receipt_ref = int(test_receipt_seq)

            payload = {
                'task': task,
                'from_owner': from_owner,
                'to_owner': to_owner,
                'commit_sha': commit_sha,
                'scopes': resolved_scopes,
                'test_receipt_sequence': receipt_ref,
                'fencing_token': row['fencing_token'],
                'summary': summary,
                'recorded_at': timestamp(),
            }
            checksum = _receipt_checksum(payload)
            seq = self.event(
                task, 'handover', from_owner,
                json.dumps(payload, sort_keys=True),
                fencing_token=row['fencing_token'],
                checksum=checksum,
            )
        return {
            'sequence': seq, 'task': task, 'from_owner': from_owner,
            'to_owner': to_owner, 'commit_sha': commit_sha, 'scopes': resolved_scopes,
            'test_receipt_sequence': receipt_ref, 'fencing_token': row['fencing_token'],
            'checksum': checksum, 'handover': payload,
        }

    def review(self, task, reviewer, decision, notes):
        """Record an independent review/acceptance decision for a completed task."""
        task, reviewer = identifier(task), identifier(reviewer)
        if decision not in ('accepted', 'rejected'):
            raise Denied("review decision must be 'accepted' or 'rejected'")
        if not notes or not notes.strip() or len(notes) > 4000:
            raise Denied('provide nonempty review notes (max 4000 characters)')

        with self.transaction():
            row = self.db.execute('SELECT * FROM tasks WHERE id=?', (task,)).fetchone()
            if not row:
                raise Denied(f'task {task} is not recorded')
            if row['state'] != 'completed':
                raise Denied(f'task {task} is {row["state"]}; must be completed before review')
            if row['requires_review'] and reviewer == row['owner']:
                raise Denied('self-acceptance is not permitted when independent review is required')
            now = timestamp()
            self.db.execute(
                'UPDATE tasks SET review_status=?, reviewer=?, updated=? WHERE id=?',
                (decision, reviewer, now, task),
            )
            detail = json.dumps({
                'decision': decision,
                'notes': notes,
                'task_owner': row['owner'],
                'reviewer': reviewer,
            }, sort_keys=True)
            seq = self.event(
                task, f'review-{decision}', reviewer, detail,
                fencing_token=row['fencing_token'],
            )
        return {
            'sequence': seq, 'task': task, 'owner': row['owner'],
            'reviewer': reviewer, 'review_status': decision,
            'requires_review': bool(row['requires_review']),
        }

    def check(self):
        """SQLite integrity check; raises Denied when the ledger is damaged."""
        rows = [r[0] for r in self.db.execute('PRAGMA integrity_check')]
        if rows != ['ok']:
            raise Denied('ledger integrity check failed: ' + '; '.join(rows[:5]))
        return {'integrity': 'ok', 'tasks': self.db.execute('SELECT COUNT(*) FROM tasks').fetchone()[0],
                'events': self.db.execute('SELECT COUNT(*) FROM events').fetchone()[0]}

    def backup(self, dest):
        """Consistent online copy (safe while other agents write); refuses to overwrite."""
        dest = Path(dest)
        if dest.is_symlink() or dest.exists():
            raise Denied(f'backup destination exists: {dest}')
        self.check()
        flags = os.O_CREAT | os.O_EXCL | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0)
        try:
            fd = os.open(str(dest), flags, 0o600)
        except FileExistsError:
            raise Denied(f'backup destination exists: {dest}')
        os.close(fd)
        try:
            out = sqlite3.connect(str(dest))
            try:
                self.db.backup(out)
            finally:
                out.close()
            copy = Guard(str(dest))
            try:
                return {'backup': str(dest), **copy.check()}
            finally:
                copy.close()
        except BaseException:
            try:
                dest.unlink()
            except OSError:
                pass
            raise

    def tasks(self):
        result = []
        for row in self.db.execute('SELECT * FROM tasks ORDER BY id'):
            item = dict(row)
            item['scopes'] = json.loads(item['scopes'])
            item['depends_on'] = json.loads(item.get('depends_on') or '[]')
            item['requires_review'] = bool(item.get('requires_review', 0))
            result.append(item)
        return result

    def history(self):
        return [dict(row) for row in self.db.execute('SELECT * FROM events ORDER BY sequence')]

    def audit(self, task, owner, repo_path, *, diff_range=None, fencing_token=None):
        """Advisory audit: compare Git working-tree or committed diff against admitted scopes."""
        task, owner = identifier(task), identifier(owner)

        repo_path = Path(repo_path)
        if not repo_path.is_dir():
            raise Denied(f'not a directory: {repo_path}')

        root = _get_git_root(repo_path)
        if repo_path.resolve() != root.resolve():
            raise Denied(f'{repo_path} is not the top-level git root (root is {root})')

        row = self.db.execute('SELECT owner, state, scopes, fencing_token FROM tasks WHERE id=?', (task,)).fetchone()
        if not row:
            raise Denied(f'task {task} is not recorded')
        if row['state'] != 'active':
            raise Denied(f'task {task} is {row["state"]}, not active')
        if row['owner'] != owner:
            raise Denied(f'owner mismatch for task {task}: recorded owner is {row["owner"]}')
        if fencing_token is not None and int(fencing_token) != row['fencing_token']:
            raise Denied(f'stale fencing token {fencing_token}; current is {row["fencing_token"]}')

        scopes = json.loads(row['scopes'])
        allowed = []
        outside = []

        if diff_range is None:
            raw = _run_git_status_z(root)
            for _, raw_path in _parse_git_status_z_entries(raw):
                norm = unicodedata.normalize('NFC', raw_path.replace('\\', '/').rstrip('/')).casefold()
                if any(_contained(norm, s) for s in scopes) and _disk_path_symlink_safe(root, raw_path, scopes):
                    allowed.append(norm)
                else:
                    outside.append(norm)
        else:
            raw = _run_git_diff_raw_z(root, diff_range)
            for raw_path, new_mode, new_sha in _parse_git_diff_raw_z(raw):
                norm = unicodedata.normalize('NFC', raw_path.replace('\\', '/').rstrip('/')).casefold()
                in_scope = any(_contained(norm, s) for s in scopes)
                if in_scope and new_mode == '120000':
                    if set(new_sha) == {'0'} or not re.fullmatch(r'[0-9a-fA-F]{7,64}', new_sha):
                        in_scope = False
                    else:
                        blob = _run_git(['cat-file', '-p', new_sha], root, text=False)
                        if blob.returncode != 0:
                            in_scope = False
                        else:
                            try:
                                target = blob.stdout.decode('utf-8', errors='strict').rstrip('\n')
                            except UnicodeDecodeError:
                                in_scope = False
                            else:
                                in_scope = _symlink_target_in_scope(raw_path, target, scopes)
                if in_scope:
                    allowed.append(norm)
                else:
                    outside.append(norm)

        allowed_sorted = sorted(set(allowed))
        outside_sorted = sorted(set(outside))
        scope_match = len(outside_sorted) == 0

        with self.transaction():
            self.event(
                task, 'audit', owner,
                json.dumps({
                    'repo_root': str(root),
                    'diff_range': diff_range,
                    'scope_match': scope_match,
                    'allowed': allowed_sorted,
                    'outside': outside_sorted,
                }, sort_keys=True),
                fencing_token=row['fencing_token'],
            )

        result = {
            'task': task,
            'owner': owner,
            'repo_root': str(root),
            'scopes': scopes,
            'allowed': allowed_sorted,
            'outside': outside_sorted,
            'scope_match': scope_match,
            'fencing_token': row['fencing_token'],
        }
        if diff_range is not None:
            result['diff_range'] = diff_range
        return result


def _contained(path, scope_path):
    """Segment-aware containment: parent scope covers child path, not vice versa."""
    path = path.rstrip('/')
    scope_path = scope_path.rstrip('/')
    return path == scope_path or path.startswith(scope_path + '/')


def status_table(tasks):
    """Monitoring view: one row per task, STALE flags expired leases of active tasks."""
    rows = [('TASK', 'OWNER', 'STATE', 'LEASE', 'TOKEN', 'REVIEW', 'SCOPES', 'BRANCH')]
    for t in tasks:
        stale = t['state'] == 'active' and _is_lease_expired(t.get('lease_expires_at'))
        lease = 'STALE' if stale else (t.get('lease_expires_at') or '-') if t['state'] == 'active' else '-'
        rows.append((t['id'], t['owner'], t['state'], lease, str(t.get('fencing_token', '')),
                     t.get('review_status') or ('required' if t['requires_review'] else '-'),
                     ','.join(t['scopes']), t.get('branch') or '-'))
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    return '\n'.join('  '.join(c.ljust(w) for c, w in zip(r, widths)).rstrip() for r in rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', default='.agentguard/state.sqlite3')
    commands = parser.add_subparsers(dest='subcommand', required=True)

    claim = commands.add_parser('claim')
    claim.add_argument('task')
    claim.add_argument('--owner', required=True)
    claim.add_argument('--scope', action='append', required=True)
    claim.add_argument('--repo', default=None)
    claim.add_argument('--lease-seconds', type=float, default=None)
    claim.add_argument('--depends-on', action='append', default=None)
    claim.add_argument('--requires-review', action='store_true')

    hb = commands.add_parser('heartbeat')
    hb.add_argument('task')
    hb.add_argument('--owner', required=True)
    hb.add_argument('--fencing-token', type=int, default=None)

    renew = commands.add_parser('renew')
    renew.add_argument('task')
    renew.add_argument('--owner', required=True)
    renew.add_argument('--lease-seconds', type=float, required=True)
    renew.add_argument('--fencing-token', type=int, default=None)

    reclaim = commands.add_parser('reclaim')
    reclaim.add_argument('task')
    reclaim.add_argument('--owner', required=True)
    reclaim.add_argument('--reason', default='stale lease reclaim')
    reclaim.add_argument('--lease-seconds', type=float, default=None)
    reclaim.add_argument('--repo', default=None)

    release = commands.add_parser('release')
    release.add_argument('task')
    release.add_argument('--owner', required=True)
    release.add_argument('--reason', required=True)
    release.add_argument('--fencing-token', type=int, default=None)

    for name in ('complete', 'abandon'):
        cmd = commands.add_parser(name)
        cmd.add_argument('task')
        cmd.add_argument('--owner', required=True)
        cmd.add_argument('--evidence' if name == 'complete' else '--reason', required=True)
        cmd.add_argument('--fencing-token', type=int, default=None)

    audit = commands.add_parser('audit')
    audit.add_argument('task')
    audit.add_argument('--owner', required=True)
    audit.add_argument('--repo', required=True)
    audit.add_argument('--diff', dest='diff_range', default=None)
    audit.add_argument('--fencing-token', type=int, default=None)

    receipt = commands.add_parser('test-receipt')
    receipt.add_argument('task')
    receipt.add_argument('--owner', required=True)
    receipt.add_argument('--command', required=True)
    receipt.add_argument('--exit-code', type=int, required=True)
    receipt.add_argument('--summary', required=True)
    receipt.add_argument('--fencing-token', type=int, default=None)

    verify = commands.add_parser('verify-receipt')
    verify.add_argument('sequence', type=int)

    handover = commands.add_parser('handover')
    handover.add_argument('task')
    handover.add_argument('--from-owner', required=True)
    handover.add_argument('--to-owner', required=True)
    handover.add_argument('--summary', required=True)
    handover.add_argument('--commit', dest='commit_sha', default='')
    handover.add_argument('--scope', action='append', default=None)
    handover.add_argument('--test-receipt', dest='test_receipt_seq', type=int, default=None)
    handover.add_argument('--fencing-token', type=int, default=None)

    review = commands.add_parser('review')
    review.add_argument('task')
    review.add_argument('--reviewer', required=True)
    review.add_argument('--decision', choices=('accepted', 'rejected'), required=True)
    review.add_argument('--notes', required=True)

    status = commands.add_parser('status')
    status.add_argument('--table', action='store_true', help='human-readable monitoring table')
    commands.add_parser('history')
    commands.add_parser('check')
    bk = commands.add_parser('backup')
    bk.add_argument('dest')
    args = parser.parse_args(argv)
    guard = None
    try:
        if args.subcommand in ('audit', 'verify-receipt', 'check', 'backup', 'status', 'history'):
            if not Path(args.db).exists():
                raise Denied(f'ledger database not found: {args.db}')
        else:
            Path(args.db).parent.mkdir(parents=True, exist_ok=True)
        guard = Guard(args.db)
        if args.subcommand == 'claim':
            result = guard.claim(args.task, args.owner, args.scope,
                                 repo_path=args.repo, lease_seconds=args.lease_seconds,
                                 depends_on=args.depends_on, requires_review=args.requires_review)
        elif args.subcommand == 'heartbeat':
            result = guard.heartbeat(args.task, args.owner, fencing_token=args.fencing_token)
        elif args.subcommand == 'renew':
            result = guard.renew(args.task, args.owner, args.lease_seconds, fencing_token=args.fencing_token)
        elif args.subcommand == 'reclaim':
            result = guard.reclaim(args.task, args.owner, lease_seconds=args.lease_seconds,
                                   reason=args.reason, repo_path=args.repo)
        elif args.subcommand == 'release':
            result = guard.release(args.task, args.owner, args.reason, fencing_token=args.fencing_token)
        elif args.subcommand == 'complete':
            result = guard.finish(args.task, args.owner, 'completed', args.evidence,
                                  fencing_token=args.fencing_token)
        elif args.subcommand == 'abandon':
            result = guard.finish(args.task, args.owner, 'abandoned', args.reason,
                                  fencing_token=args.fencing_token)
        elif args.subcommand == 'audit':
            result = guard.audit(args.task, args.owner, args.repo,
                                 diff_range=args.diff_range, fencing_token=args.fencing_token)
            if not result['scope_match']:
                print(json.dumps(result, indent=2))
                return 1
        elif args.subcommand == 'test-receipt':
            result = guard.record_test_receipt(args.task, args.owner, args.command,
                                               args.exit_code, args.summary,
                                               fencing_token=args.fencing_token)
        elif args.subcommand == 'verify-receipt':
            result = guard.verify_test_receipt(args.sequence)
            if not result['valid']:
                print(json.dumps(result, indent=2))
                return 1
        elif args.subcommand == 'handover':
            result = guard.handover(
                args.task, args.from_owner, args.to_owner, args.summary,
                commit_sha=args.commit_sha, scope_paths=args.scope,
                test_receipt_seq=args.test_receipt_seq, fencing_token=args.fencing_token,
            )
        elif args.subcommand == 'check':
            result = guard.check()
        elif args.subcommand == 'backup':
            result = guard.backup(args.dest)
        elif args.subcommand == 'review':
            result = guard.review(args.task, args.reviewer, args.decision, args.notes)
        else:
            result = guard.tasks() if args.subcommand == 'status' else guard.history()
        if args.subcommand == 'status' and args.table:
            print(status_table(result))
        else:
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
