import concurrent.futures
import tempfile
import threading
import unittest
from pathlib import Path

from agentguard import Guard, Denied, scope, overlaps


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'state.db'
        self.guard = Guard(self.path)

    def tearDown(self):
        self.guard.close()
        self.temp.cleanup()

    def test_independent_tasks(self):
        self.guard.claim('A', 'one', ['src/player'])
        self.guard.claim('B', 'two', ['src/security'])
        self.assertEqual(len(self.guard.tasks()), 2)

    def test_parent_child_conflict(self):
        self.guard.claim('A', 'one', ['src/player'])
        with self.assertRaises(Denied):
            self.guard.claim('B', 'two', ['src/player/view.py'])
        with self.assertRaises(Denied):
            self.guard.claim('C', 'two', ['src'])
        self.assertEqual(len(self.guard.history()), 1)

    def test_case_alias_conflict(self):
        self.guard.claim('A', 'one', ['Src/UI.py'])
        with self.assertRaises(Denied):
            self.guard.claim('B', 'two', ['src/ui.py'])

    def test_similar_prefix_not_conflict(self):
        self.assertFalse(overlaps('src/ui', 'src/ui2'))

    def test_duplicate_active_and_completed(self):
        self.guard.claim('A', 'one', ['src/a.py'])
        with self.assertRaises(Denied):
            self.guard.claim('A', 'two', ['src/b.py'])
        self.guard.finish('A', 'one', 'completed', 'reviewed test output')
        with self.assertRaises(Denied):
            self.guard.claim('A', 'one', ['src/a.py'])
        self.guard.claim('B', 'two', ['src/a.py'])

    def test_wrong_owner_and_empty_evidence(self):
        self.guard.claim('A', 'one', ['src/a.py'])
        with self.assertRaises(Denied):
            self.guard.finish('A', 'two', 'completed', 'tests')
        with self.assertRaises(Denied):
            self.guard.finish('A', 'one', 'completed', '   ')
        self.assertEqual(self.guard.tasks()[0]['state'], 'active')

    def test_abandon_releases_scope_but_preserves_history(self):
        self.guard.claim('A', 'one', ['src'])
        self.guard.finish('A', 'one', 'abandoned', 'reviewed safe to retry')
        self.guard.claim('B', 'two', ['src'])
        self.assertEqual([x['action'] for x in self.guard.history()], ['claimed', 'abandoned', 'claimed'])

    def test_invalid_scopes(self):
        for value in ('', '/', '/tmp', '../x', 'src/../x', 'src//x', '.', 'C:/x', 'a\\b', 'a\n'):
            with self.subTest(value=value), self.assertRaises(Denied):
                scope(value)

    def test_invalid_identifiers(self):
        with self.assertRaises(Denied):
            self.guard.claim('bad id', 'one', ['src'])

    def test_atomic_concurrent_claims(self):
        gate = threading.Barrier(8)
        def attempt(i):
            g = Guard(self.path)
            try:
                gate.wait(timeout=10)
                try:
                    g.claim(f'T{i}', f'agent{i}', ['src/shared'])
                    return True
                except Denied:
                    return False
            finally:
                g.close()
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(attempt, range(8)))
        self.assertEqual(sum(results), 1)
        self.assertEqual(len(self.guard.tasks()), 1)
        self.assertEqual(len(self.guard.history()), 1)

    def test_state_survives_reopen(self):
        self.guard.claim('A', 'one', ['src'])
        other = Guard(self.path)
        try:
            with self.assertRaises(Denied):
                other.claim('B', 'two', ['src/a'])
        finally:
            other.close()


if __name__ == '__main__':
    unittest.main()
