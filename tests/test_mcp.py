import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SERVER = str(Path(__file__).resolve().parent.parent / 'yasguard_mcp.py')


class McpTests(unittest.TestCase):
    def test_stdio_protocol_claim_overlap_status(self):
        with tempfile.TemporaryDirectory() as t:
            reqs = [
                {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-03-26'}},
                {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
                {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'},
                {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': 'yasguard_claim', 'arguments': {'task': 'M1', 'owner': 'a', 'scopes': ['src']}}},
                {'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call', 'params': {'name': 'yasguard_claim', 'arguments': {'task': 'M2', 'owner': 'b', 'scopes': ['src/x']}}},
                {'jsonrpc': '2.0', 'id': 5, 'method': 'tools/call', 'params': {'name': 'yasguard_status', 'arguments': {}}},
                {'jsonrpc': '2.0', 'id': 6, 'method': 'tools/call', 'params': {'name': 'yasguard_claim', 'arguments': {}}},
            ]
            out = subprocess.run([sys.executable, SERVER, '--db', str(Path(t) / 's.db')],
                                 input='\n'.join(json.dumps(r) for r in reqs) + '\nnot json\n',
                                 capture_output=True, text=True, timeout=30).stdout
            r = {x['id']: x for x in map(json.loads, out.splitlines())}
            self.assertEqual(r[1]['result']['serverInfo']['name'], 'yasguard')
            self.assertEqual(len(r[2]['result']['tools']), 5)
            self.assertNotIn('isError', r[3]['result'])
            self.assertTrue(r[4]['result']['isError'])  # overlap denied
            self.assertIn('M1', r[5]['result']['content'][0]['text'])
            self.assertTrue(r[6]['result']['isError'])  # missing args fail closed
            self.assertEqual(r[None]['error']['code'], -32700)

    def test_scopes_must_be_list_of_strings(self):
        with tempfile.TemporaryDirectory() as t:
            reqs = [
                {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'yasguard_claim', 'arguments': {'task': 'S1', 'owner': 'a', 'scopes': 'src'}}},
                {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': 'yasguard_claim', 'arguments': {'task': 'S2', 'owner': 'a', 'scopes': [123]}}},
                {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': 'yasguard_status', 'arguments': {}}},
            ]
            out = subprocess.run([sys.executable, SERVER, '--db', str(Path(t) / 's.db')],
                                 input='\n'.join(json.dumps(r) for r in reqs) + '\n',
                                 capture_output=True, text=True, timeout=30).stdout
            r = {x['id']: x for x in map(json.loads, out.splitlines())}
            self.assertTrue(r[1]['result']['isError'])
            self.assertIn('list of strings', r[1]['result']['content'][0]['text'])
            self.assertTrue(r[2]['result']['isError'])
            self.assertNotIn('S1', r[3]['result']['content'][0]['text'])

    def test_missing_db_value_exits_cleanly(self):
        proc = subprocess.run([sys.executable, SERVER, '--db'], capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, 2)
        self.assertIn('expected one argument', proc.stderr)
        self.assertNotIn('Traceback', proc.stderr)

    def test_malformed_jsonrpc_shapes_and_types_do_not_crash(self):
        with tempfile.TemporaryDirectory() as t:
            lines = [
                json.dumps([]),
                json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list', 'params': []}),
                json.dumps({'jsonrpc': '2.0', 'id': 2, 'method': 'initialize', 'params': 'bad'}),
                json.dumps({'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': 'yasguard_heartbeat', 'arguments': {'task': 'T', 'owner': 'a', 'fencing_token': 'notint'}}}),
                json.dumps({'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call', 'params': {'name': 'yasguard_claim', 'arguments': {'task': 123, 'owner': 'a', 'scopes': ['src']}}}),
                'x' * (1024 * 1024 + 10),
                json.dumps({'jsonrpc': '2.0', 'id': 5, 'method': 'ping'}),
            ]
            proc = subprocess.run([sys.executable, SERVER, '--db', str(Path(t) / 's.db')],
                                  input='\n'.join(lines) + '\n',
                                  capture_output=True, text=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            replies = [json.loads(line) for line in proc.stdout.splitlines()]
            by_id = {x['id']: x for x in replies if x.get('id') is not None}
            null_errs = [x['error']['code'] for x in replies if x.get('id') is None]
            self.assertIn(-32602, null_errs)
            self.assertIn(-32600, null_errs)
            self.assertEqual(by_id[1]['error']['code'], -32602)
            self.assertEqual(by_id[2]['error']['code'], -32602)
            self.assertTrue(by_id[3]['result']['isError'])
            self.assertTrue(by_id[4]['result']['isError'])
            self.assertEqual(by_id[5]['result'], {})

    def test_repo_root_allowlist_denies_outside_repo(self):
        with tempfile.TemporaryDirectory() as t:
            allowed = Path(t) / 'allowed'
            other = Path(t) / 'other'
            allowed.mkdir()
            other.mkdir()
            req = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {
                'name': 'yasguard_claim',
                'arguments': {'task': 'R1', 'owner': 'a', 'scopes': ['src'], 'repo': str(other)},
            }}
            proc = subprocess.run([sys.executable, SERVER, '--db', str(Path(t) / 's.db'), '--repo-root', str(allowed)],
                                  input=json.dumps(req) + '\n',
                                  capture_output=True, text=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            r = json.loads(proc.stdout.strip())
            self.assertTrue(r['result']['isError'])
            self.assertIn('--repo-root', r['result']['content'][0]['text'])

    def test_audit_scope_mismatch_sets_is_error(self):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t) / 'repo'
            repo.mkdir()
            subprocess.run(['git', 'init', str(repo)], check=True, capture_output=True)
            (repo / 'outside.txt').write_text('x', encoding='utf-8')
            reqs = [
                {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'yasguard_claim', 'arguments': {'task': 'A1', 'owner': 'a', 'scopes': ['src'], 'repo': str(repo)}}},
                {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': 'yasguard_audit', 'arguments': {'task': 'A1', 'owner': 'a', 'repo': str(repo)}}},
            ]
            out = subprocess.run([sys.executable, SERVER, '--db', str(Path(t) / 's.db')],
                                 input='\n'.join(json.dumps(r) for r in reqs) + '\n',
                                 capture_output=True, text=True, timeout=30).stdout
            r = {x['id']: x for x in map(json.loads, out.splitlines())}
            self.assertTrue(r[2]['result']['isError'])
            payload = json.loads(r[2]['result']['content'][0]['text'])
            self.assertFalse(payload['scope_match'])


if __name__ == '__main__':
    unittest.main()
