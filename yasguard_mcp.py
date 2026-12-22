"""Minimal stdlib MCP (stdio, newline-delimited JSON-RPC) server exposing YasGuard to MCP agents.
Advisory only: the same cooperative checks as the CLI. Ledger: --db or $YASGUARD_DB."""
import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

from agentguard import Guard, Denied, status_table

S = {'type': 'string'}
MAX_LINE_BYTES = 1024 * 1024


def _tool(desc, props, req):
    return {'description': desc, 'inputSchema': {'type': 'object', 'properties': props, 'required': req}}


TOOLS = {
    'yasguard_status': _tool('List tasks, owners, scopes, leases (STALE = expired).', {}, []),
    'yasguard_claim': _tool('Claim a task and file/dir scopes; denied on overlap.',
                            {'task': S, 'owner': S, 'scopes': {'type': 'array', 'items': S}, 'repo': S,
                             'lease_seconds': {'type': 'number'}}, ['task', 'owner', 'scopes']),
    'yasguard_heartbeat': _tool('Refresh the lease of your task.',
                                {'task': S, 'owner': S, 'fencing_token': {'type': 'integer'}}, ['task', 'owner']),
    'yasguard_audit': _tool('Audit repo changes against your claimed scopes.',
                            {'task': S, 'owner': S, 'repo': S, 'fencing_token': {'type': 'integer'}},
                            ['task', 'owner', 'repo']),
    'yasguard_complete': _tool('Complete your task with evidence.',
                               {'task': S, 'owner': S, 'evidence': S, 'fencing_token': {'type': 'integer'}},
                               ['task', 'owner', 'evidence']),
}


def _validate_args(name, args):
    if name not in TOOLS:
        raise Denied(f'unknown tool {name}')
    if not isinstance(args, dict):
        raise Denied('arguments must be an object')
    schema = TOOLS[name]['inputSchema']
    for req in schema['required']:
        if req not in args:
            raise Denied(f'missing required argument: {req}')
    for key, spec in schema['properties'].items():
        if key not in args or args[key] is None:
            continue
        val = args[key]
        kind = spec['type']
        if kind == 'string' and not isinstance(val, str):
            raise Denied(f'{key} must be a string')
        if kind == 'integer' and (isinstance(val, bool) or not isinstance(val, int)):
            raise Denied(f'{key} must be an integer')
        if kind == 'number' and (isinstance(val, bool) or not isinstance(val, (int, float))):
            raise Denied(f'{key} must be a number')
        if kind == 'array':
            if not isinstance(val, list) or not val or not all(isinstance(x, str) for x in val):
                raise Denied(f'{key} must be a non-empty list of strings')


def _check_repo_root(repo, repo_root):
    if repo is None or not repo_root:
        return
    base = Path(repo_root).resolve()
    target = Path(repo).resolve()
    if target != base and base not in target.parents:
        raise Denied('repo path is outside allowed --repo-root')


def call(db, name, a, *, repo_root=None):
    _validate_args(name, a)
    if name in ('yasguard_claim', 'yasguard_audit'):
        _check_repo_root(a.get('repo'), repo_root)
    g = Guard(db)
    try:
        if name == 'yasguard_status':
            return status_table(g.tasks())
        if name == 'yasguard_claim':
            r = g.claim(a['task'], a['owner'], a['scopes'], repo_path=a.get('repo'), lease_seconds=a.get('lease_seconds'))
        elif name == 'yasguard_heartbeat':
            r = g.heartbeat(a['task'], a['owner'], fencing_token=a.get('fencing_token'))
        elif name == 'yasguard_audit':
            r = g.audit(a['task'], a['owner'], a['repo'], fencing_token=a.get('fencing_token'))
        elif name == 'yasguard_complete':
            r = g.finish(a['task'], a['owner'], 'completed', a['evidence'], fencing_token=a.get('fencing_token'))
        else:
            raise Denied(f'unknown tool {name}')
        return json.dumps(r, indent=2)
    finally:
        g.close()


def handle(db, msg, *, repo_root=None):
    if not isinstance(msg, dict):
        return {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32602, 'message': 'invalid request: expected object'}}
    m, i = msg.get('method'), msg.get('id')
    params = msg.get('params')
    if params is not None and not isinstance(params, dict):
        if i is None:
            return None
        return {'jsonrpc': '2.0', 'id': i, 'error': {'code': -32602, 'message': 'invalid params: expected object'}}
    if i is None:
        return None  # notification
    if m == 'initialize':
        p = params or {}
        res = {'protocolVersion': p.get('protocolVersion', '2025-03-26'),
               'capabilities': {'tools': {}}, 'serverInfo': {'name': 'yasguard', 'version': '0.1.0'}}
    elif m == 'tools/list':
        res = {'tools': [{'name': n, **t} for n, t in TOOLS.items()]}
    elif m == 'tools/call':
        p = params or {}
        try:
            text = call(db, p.get('name'), {} if p.get('arguments') is None else p.get('arguments'), repo_root=repo_root)
            res = {'content': [{'type': 'text', 'text': text}]}
            if p.get('name') == 'yasguard_audit' and not json.loads(text).get('scope_match', True):
                res['isError'] = True
        except (Denied, sqlite3.Error, OSError, KeyError, TypeError, ValueError) as e:
            res = {'isError': True, 'content': [{'type': 'text', 'text': f'AgentGuard: {e!r}' if isinstance(e, KeyError) else f'AgentGuard: {e}'}]}
    elif m == 'ping':
        res = {}
    else:
        return {'jsonrpc': '2.0', 'id': i, 'error': {'code': -32601, 'message': 'method not found'}}
    return {'jsonrpc': '2.0', 'id': i, 'result': res}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', default=os.environ.get('YASGUARD_DB', '.agentguard/state.sqlite3'))
    parser.add_argument('--repo-root', default=None, help='optional allowlist restricting repo paths')
    args = parser.parse_args(argv)
    db = args.db
    os.makedirs(os.path.dirname(os.path.abspath(db)), exist_ok=True)
    while True:
        line = sys.stdin.readline(MAX_LINE_BYTES + 1)
        if not line:
            break
        if len(line) > MAX_LINE_BYTES:
            if not line.endswith('\n'):
                while True:
                    chunk = sys.stdin.readline(MAX_LINE_BYTES)
                    if not chunk or chunk.endswith('\n'):
                        break
            out = {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32600, 'message': 'request too large'}}
        elif not line.strip():
            continue
        else:
            try:
                out = handle(db, json.loads(line), repo_root=args.repo_root)
            except json.JSONDecodeError:
                out = {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': 'parse error'}}
        if out:
            sys.stdout.write(json.dumps(out) + '\n')
            sys.stdout.flush()
    return 0


if __name__ == '__main__':
    sys.exit(main())
