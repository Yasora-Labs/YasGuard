"""Minimal stdlib MCP (stdio, newline-delimited JSON-RPC) server exposing YasGuard to MCP agents.
Advisory only: the same cooperative checks as the CLI. Ledger: --db or $YASGUARD_DB."""
import json
import os
import sqlite3
import sys

from agentguard import Guard, Denied, status_table

S = {'type': 'string'}


def _tool(desc, props, req):
    return {'description': desc, 'inputSchema': {'type': 'object', 'properties': props, 'required': req}}


TOOLS = {
    'yasguard_status': _tool('List tasks, owners, scopes, leases (STALE = expired).', {}, []),
    'yasguard_claim': _tool('Claim a task and file/dir scopes; denied on overlap.',
                            {'task': S, 'owner': S, 'scopes': {'type': 'array', 'items': S}, 'repo': S,
                             'lease_seconds': {'type': 'number'}}, ['task', 'owner', 'scopes']),
    'yasguard_heartbeat': _tool('Refresh the lease of your task.', {'task': S, 'owner': S, 'fencing_token': {'type': 'integer'}}, ['task', 'owner']),
    'yasguard_audit': _tool('Audit repo changes against your claimed scopes.', {'task': S, 'owner': S, 'repo': S}, ['task', 'owner', 'repo']),
    'yasguard_complete': _tool('Complete your task with evidence.', {'task': S, 'owner': S, 'evidence': S}, ['task', 'owner', 'evidence']),
}


def call(db, name, a):
    g = Guard(db)
    try:
        if name == 'yasguard_status':
            return status_table(g.tasks())
        if name == 'yasguard_claim':
            r = g.claim(a['task'], a['owner'], a['scopes'], repo_path=a.get('repo'), lease_seconds=a.get('lease_seconds'))
        elif name == 'yasguard_heartbeat':
            r = g.heartbeat(a['task'], a['owner'], fencing_token=a.get('fencing_token'))
        elif name == 'yasguard_audit':
            r = g.audit(a['task'], a['owner'], a['repo'])
        elif name == 'yasguard_complete':
            r = g.finish(a['task'], a['owner'], 'completed', a['evidence'])
        else:
            raise Denied(f'unknown tool {name}')
        return json.dumps(r, indent=2)
    finally:
        g.close()


def handle(db, msg):
    m, i = msg.get('method'), msg.get('id')
    if i is None:
        return None  # notification
    if m == 'initialize':
        res = {'protocolVersion': msg.get('params', {}).get('protocolVersion', '2025-03-26'),
               'capabilities': {'tools': {}}, 'serverInfo': {'name': 'yasguard', 'version': '0.1.0'}}
    elif m == 'tools/list':
        res = {'tools': [{'name': n, **t} for n, t in TOOLS.items()]}
    elif m == 'tools/call':
        p = msg.get('params', {})
        try:
            res = {'content': [{'type': 'text', 'text': call(db, p.get('name'), p.get('arguments') or {})}]}
        except (Denied, sqlite3.Error, OSError, KeyError) as e:
            res = {'isError': True, 'content': [{'type': 'text', 'text': f'AgentGuard: {e!r}' if isinstance(e, KeyError) else f'AgentGuard: {e}'}]}
    elif m == 'ping':
        res = {}
    else:
        return {'jsonrpc': '2.0', 'id': i, 'error': {'code': -32601, 'message': 'method not found'}}
    return {'jsonrpc': '2.0', 'id': i, 'result': res}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    db = argv[argv.index('--db') + 1] if '--db' in argv else os.environ.get('YASGUARD_DB', '.agentguard/state.sqlite3')
    os.makedirs(os.path.dirname(os.path.abspath(db)), exist_ok=True)
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            out = handle(db, json.loads(line))
        except json.JSONDecodeError:
            out = {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': 'parse error'}}
        if out:
            sys.stdout.write(json.dumps(out) + '\n')
            sys.stdout.flush()
    return 0


if __name__ == '__main__':
    sys.exit(main())
