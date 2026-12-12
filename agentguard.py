"""Cooperative, local task admission for independent coding agents."""
import argparse
import json
import re
import sqlite3
import sys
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


class Guard:
    def __init__(self, path):
        self.db = sqlite3.connect(path, timeout=10, isolation_level=None)
        self.db.row_factory = sqlite3.Row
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
    commands.add_parser('status')
    commands.add_parser('history')
    args = parser.parse_args(argv)
    guard = None
    try:
        Path(args.db).parent.mkdir(parents=True, exist_ok=True)
        guard = Guard(args.db)
        if args.command == 'claim':
            result = guard.claim(args.task, args.owner, args.scope)
        elif args.command == 'complete':
            result = guard.finish(args.task, args.owner, 'completed', args.evidence)
        elif args.command == 'abandon':
            result = guard.finish(args.task, args.owner, 'abandoned', args.reason)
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
