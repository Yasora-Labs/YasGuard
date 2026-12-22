"""DB integrity, partial-write rollback, backup/restore. Receipts are checksummed, NOT tamper-proof."""
import contextlib
import io
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from agentguard import Guard, Denied, main


def cli(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = main(list(args))
    return rc, out.getvalue(), err.getvalue()


class IntegrityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.db = str(self.dir / 'state.sqlite3')

    def tearDown(self):
        self.tmp.cleanup()

    def test_garbage_ledger_fails_closed_without_traceback(self):
        Path(self.db).write_bytes(b'not a sqlite file' * 100)
        for cmd in (['status'], ['check'], ['claim', 'T', '--owner', 'a', '--scope', 'src']):
            rc, _, err = cli('--db', self.db, *cmd)
            self.assertEqual(rc, 2, cmd)
            self.assertIn('AgentGuard:', err)

    def test_truncated_ledger_detected_by_check(self):
        g = Guard(self.db)
        for i in range(40):
            g.claim(f'T{i}', 'a', [f'd{i}'])
        g.close()
        data = Path(self.db).read_bytes()
        Path(self.db).write_bytes(data[: len(data) // 2])
        rc, _, err = cli('--db', self.db, 'check')
        self.assertEqual(rc, 2)

    def test_partial_write_rolls_back_whole_claim(self):
        g = Guard(self.db)
        with mock.patch.object(Guard, 'event', side_effect=RuntimeError('crash mid-claim')):
            with self.assertRaises(RuntimeError):
                g.claim('P', 'a', ['src'])
        self.assertEqual(g.tasks(), [])  # task row did not survive without its event
        g.claim('P', 'a', ['src'])  # scope is not wedged
        g.close()

    def test_backup_restore_roundtrip_keeps_fencing_continuity(self):
        g = Guard(self.db)
        g.claim('A', 'a', ['src'], lease_seconds=60)
        g.close()
        bak = str(self.dir / 'bak.sqlite3')
        rc, out, _ = cli('--db', self.db, 'backup', bak)
        self.assertEqual(rc, 0, out)
        rc, _, err = cli('--db', self.db, 'backup', bak)
        self.assertEqual(rc, 2)  # never overwrites
        # Simulate loss of the live ledger, restore from the backup, keep working.
        Path(self.db).unlink()
        Path(bak).replace(self.db)
        self.assertEqual(cli('--db', self.db, 'check')[0], 0)
        g = Guard(self.db)
        self.assertEqual(g.tasks()[0]['id'], 'A')
        with self.assertRaises(Denied):
            g.claim('B', 'b', ['src'])  # still blocked after restore
        self.assertEqual(g.claim('C', 'c', ['docs'])['fencing_token'], 2)
        g.close()

    def test_check_missing_ledger_does_not_create_it(self):
        rc, _, _ = cli('--db', str(self.dir / 'none.sqlite3'), 'check')
        self.assertEqual(rc, 2)
        self.assertFalse((self.dir / 'none.sqlite3').exists())


if __name__ == '__main__':
    unittest.main()
