"""DB integrity, partial-write rollback, backup/restore. Receipts are checksummed, NOT tamper-proof."""
import contextlib
import io
import json
import os
import stat
import subprocess
import tempfile
import unicodedata
import unittest
from unittest import mock
from pathlib import Path

from agentguard import Guard, Denied, _parse_git_diff_raw_z, main, scope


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

    def test_status_and_history_missing_ledger_do_not_create_it(self):
        for cmd in ('status', 'history'):
            missing = self.dir / f'missing-{cmd}.sqlite3'
            rc, _, err = cli('--db', str(missing), cmd)
            self.assertEqual(rc, 2, cmd)
            self.assertIn('AgentGuard:', err)
            self.assertFalse(missing.exists(), cmd)

    def test_cli_test_receipt_records_and_verifies(self):
        rc, _, err = cli('--db', self.db, 'claim', 'T1', '--owner', 'alice', '--scope', 'src')
        self.assertEqual(rc, 0, err)
        rc, out, err = cli('--db', self.db, 'test-receipt', 'T1', '--owner', 'alice',
                           '--command', 'pytest', '--exit-code', '0', '--summary', 'ok',
                           '--fencing-token', '1')
        self.assertEqual(rc, 0, err)
        rec = json.loads(out)
        self.assertIn('sequence', rec)
        self.assertIn('checksum', rec)
        rc, vout, err = cli('--db', self.db, 'verify-receipt', str(rec['sequence']))
        self.assertEqual(rc, 0, err)
        verified = json.loads(vout)
        self.assertTrue(verified['valid'])
        self.assertEqual(verified['receipt']['command'], 'pytest')
        self.assertTrue(verified['receipt']['passed'])

    def test_fsmonitor_disabled_on_audit_and_diff(self):
        repo = self.dir / 'repo'
        repo.mkdir()
        (repo / 'src').mkdir()
        (repo / 'src' / 'a.txt').write_text('one', encoding='utf-8')
        subprocess.run(['git', 'init', str(repo)], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
        subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
        subprocess.run(['git', '-C', str(repo), 'add', '.'], check=True)
        subprocess.run(['git', '-C', str(repo), 'commit', '-m', 'init'], check=True, capture_output=True)
        marker = self.dir / 'fsmonitor-ran'
        subprocess.run(['git', '-C', str(repo), 'config', 'core.fsmonitor', f'touch {marker}'], check=True)
        (repo / 'src' / 'a.txt').write_text('two', encoding='utf-8')
        g = Guard(self.db)
        try:
            g.claim('F1', 'alice', ['src'], repo_path=repo)
            g.audit('F1', 'alice', repo)
            g.audit('F1', 'alice', repo, diff_range='HEAD')
        finally:
            g.close()
        self.assertFalse(marker.exists())

    def test_unicode_nfc_nfd_normalization(self):
        nfc = unicodedata.normalize('NFC', 'café.py')
        nfd = unicodedata.normalize('NFD', 'café.py')
        self.assertEqual(scope(f'src/{nfc}'), scope(f'src/{nfd}'))
        g = Guard(self.db)
        try:
            g.claim('U1', 'a1', [f'src/{nfc}'])
            with self.assertRaises(Denied):
                g.claim('U2', 'a2', [f'src/{nfd}'])
        finally:
            g.close()

    def test_windows_reserved_and_trailing_scope_denied(self):
        for bad in ('src/nul', 'src/CON.txt', 'src/aux/x', 'src/file.', 'src/file ', 'src/file\x7f'):
            with self.subTest(bad=bad), self.assertRaises(Denied):
                scope(bad)

    def test_backup_rejects_dangling_symlink(self):
        g = Guard(self.db)
        try:
            g.claim('B1', 'a', ['src'])
            target = self.dir / 'outside-target.sqlite3'
            link = self.dir / 'bak-link.sqlite3'
            link.symlink_to(target)
            with self.assertRaises(Denied):
                g.backup(link)
            self.assertFalse(target.exists())
        finally:
            g.close()

    def test_parse_git_diff_raw_z_validates_paths(self):
        raw_traverse = b':100644 100644 1111111 2222222 M\x00src/../secret.txt\x00'
        raw_backslash = b':100644 100644 1111111 2222222 M\x00src\\sub\\file.py\x00'
        for raw in (raw_traverse, raw_backslash):
            with self.assertRaises(Denied):
                _parse_git_diff_raw_z(raw)

    def test_diff_symlink_zero_sha_and_invalid_utf8_fail_closed(self):
        repo = self.dir / 'srepo'
        repo.mkdir()
        subprocess.run(['git', 'init', str(repo)], check=True, capture_output=True)
        g = Guard(self.db)
        try:
            g.claim('S1', 'a', ['src'])
            raw_zero = b':120000 120000 1111111 0000000 M\x00src/link\x00'
            with mock.patch('agentguard._get_git_root', return_value=repo), \
                 mock.patch('agentguard._run_git_diff_raw_z', return_value=raw_zero):
                res = g.audit('S1', 'a', repo, diff_range='HEAD')
            self.assertFalse(res['scope_match'])
            self.assertEqual(res['outside'], ['src/link'])

            raw_sha = b':120000 120000 1111111 abcdef0 M\x00src/link\x00'
            bad_blob = subprocess.CompletedProcess(['git'], 0, stdout=b'\xff\xfe', stderr=b'')
            with mock.patch('agentguard._get_git_root', return_value=repo), \
                 mock.patch('agentguard._run_git_diff_raw_z', return_value=raw_sha), \
                 mock.patch('agentguard._run_git', return_value=bad_blob):
                res = g.audit('S1', 'a', repo, diff_range='HEAD')
            self.assertFalse(res['scope_match'])
            self.assertEqual(res['outside'], ['src/link'])
        finally:
            g.close()

    def test_unstaged_typechange_reports_escaping_symlink_outside(self):
        repo = self.dir / 'trepo'
        repo.mkdir()
        (repo / 'src').mkdir()
        (repo / 'src' / 'tracked.txt').write_text('ok', encoding='utf-8')
        subprocess.run(['git', 'init', str(repo)], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
        subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
        subprocess.run(['git', '-C', str(repo), 'add', '.'], check=True)
        subprocess.run(['git', '-C', str(repo), 'commit', '-m', 'init'], check=True, capture_output=True)
        (repo / 'src' / 'tracked.txt').unlink()
        (repo / 'src' / 'tracked.txt').symlink_to('../secret.txt')
        rc, _, err = cli('--db', self.db, 'claim', 'TC1', '--owner', 'a', '--scope', 'src')
        self.assertEqual(rc, 0, err)
        rc, out, err = cli('--db', self.db, 'audit', 'TC1', '--owner', 'a', '--repo', str(repo))
        self.assertEqual(rc, 1, err)
        payload = json.loads(out)
        self.assertFalse(payload['scope_match'])
        self.assertEqual(payload['outside'], ['src/tracked.txt'])

    def test_db_mode_0600_and_command_length_cap(self):
        g = Guard(self.db)
        try:
            if os.name == 'posix':
                mode = stat.S_IMODE(os.stat(self.db).st_mode)
                self.assertEqual(mode, 0o600)
            g.claim('C1', 'a', ['src'])
            with self.assertRaises(Denied):
                g.record_test_receipt('C1', 'a', 'x' * 4001, 0, 'ok')
        finally:
            g.close()


if __name__ == '__main__':
    unittest.main()
