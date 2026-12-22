"""Reproducible multi-agent stress scenarios (real OS processes, one shared ledger)."""
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from agentguard import Guard, overlaps, status_table

SCRIPT = str(Path(__file__).resolve().parent.parent / 'agentguard.py')


def _spawn(db, *args):
    return subprocess.Popen([sys.executable, SCRIPT, '--db', db, *args],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def _wait(procs):
    codes = []
    for p in procs:
        codes.append(p.wait(timeout=60))
        p.stdout.close()
        p.stderr.close()
    return codes


class StressTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / 'state.sqlite3')
        Guard(self.db).close()

    def tearDown(self):
        self.tmp.cleanup()

    def test_many_agents_contending_on_overlapping_scopes(self):
        # 4 groups x 6 agents; within a group scopes are the same dir, a child, or the parent.
        scopes = ['g{g}', 'g{g}/sub', 'g{g}/sub/deep', 'g{g}', 'g{g}/other', 'g{g}']
        jobs = [(f'T{g}-{i}', f'agent-{g}-{i}', s.format(g=g))
                for g in range(4) for i, s in enumerate(scopes)]
        codes = _wait([_spawn(self.db, 'claim', t, '--owner', o, '--scope', sc) for t, o, sc in jobs])
        self.assertTrue(all(c in (0, 2) for c in codes), codes)
        guard = Guard(self.db)
        try:
            active = [t for t in guard.tasks() if t['state'] == 'active']
            # Invariant: no two active tasks hold overlapping scopes; every group has a winner.
            for i, a in enumerate(active):
                for b in active[i + 1:]:
                    self.assertFalse(any(overlaps(x, y) for x in a['scopes'] for y in b['scopes']),
                                     (a['id'], b['id']))
            for g in range(4):
                self.assertTrue(any(t['scopes'][0].startswith(f'g{g}') for t in active))
            tokens = [t['fencing_token'] for t in active]
            self.assertEqual(len(tokens), len(set(tokens)))
            seqs = [e['sequence'] for e in guard.history()]
            self.assertEqual(seqs, list(range(1, len(seqs) + 1)))
            self.assertEqual(sum(1 for t in guard.tasks()), len(active))  # losers leave no rows
        finally:
            guard.close()

    def test_agent_crash_then_single_rescuer_wins_and_old_token_fenced(self):
        p = _spawn(self.db, 'claim', 'CR', '--owner', 'crasher', '--scope', 'src', '--lease-seconds', '0.2')
        self.assertEqual(_wait([p]), [0])
        # The crashed agent never heartbeats; scope stays blocked until the lease expires.
        self.assertEqual(_wait([_spawn(self.db, 'claim', 'X', '--owner', 'other', '--scope', 'src')]), [2])
        time.sleep(0.4)
        codes = _wait([_spawn(self.db, 'reclaim', 'CR', '--owner', f'r{i}', '--lease-seconds', '30')
                       for i in range(8)])
        self.assertEqual(sorted(codes), [0] + [2] * 7)
        # A zombie heartbeat carrying the pre-crash token must be rejected.
        self.assertEqual(_wait([_spawn(self.db, 'heartbeat', 'CR', '--owner', 'crasher', '--fencing-token', '1')]), [2])

    def test_status_table_flags_stale_leases(self):
        _wait([_spawn(self.db, 'claim', 'S1', '--owner', 'a', '--scope', 'x', '--lease-seconds', '0.05'),
               _spawn(self.db, 'claim', 'S2', '--owner', 'b', '--scope', 'y', '--lease-seconds', '600')])
        time.sleep(0.2)
        guard = Guard(self.db)
        try:
            rows = {r.split()[0]: r for r in status_table(guard.tasks()).splitlines()[1:]}
        finally:
            guard.close()
        self.assertIn('STALE', rows['S1'])
        self.assertNotIn('STALE', rows['S2'])


if __name__ == '__main__':
    unittest.main()
