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


if __name__ == '__main__':
    unittest.main()
