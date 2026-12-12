"""Independent release-review regressions (ChatGPT)."""
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agentguard import Denied, _git_env, _parse_git_status_z, main


class ReleaseReviewTests(unittest.TestCase):
    def test_unknown_status_denied(self):
        for raw in (b'ZZ src/x\0', b'   src/x\0', b'!! src/x\0'):
            with self.subTest(raw=raw), self.assertRaises(Denied):
                _parse_git_status_z(raw)

    def test_nonportable_paths_denied(self):
        for raw in (b'?? src\\x\0', b'?? src/../x\0', b'?? /src/x\0', b'?? \xff\0'):
            with self.subTest(raw=raw), self.assertRaises(Denied):
                _parse_git_status_z(raw)

    def test_copy_and_worktree_rename_both_paths(self):
        for status in (b'C ', b' R', b' C'):
            with self.subTest(status=status):
                self.assertEqual(_parse_git_status_z(status + b' new\0old\0'),
                                 ['old', 'new'])

    def test_missing_ledger_does_not_create_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'new' / 'state.sqlite3'
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main(['--db', str(path), 'audit', 'A',
                                       '--owner', 'one', '--repo', tmp]), 2)
            self.assertFalse(path.parent.exists())

    def test_inherited_git_overrides_removed(self):
        with mock.patch.dict(os.environ, {'GIT_INDEX_FILE': 'other', 'GIT_DIR': 'other'}):
            env = _git_env()
        self.assertNotIn('GIT_INDEX_FILE', env)
        self.assertNotIn('GIT_DIR', env)
        self.assertEqual(env['GIT_OPTIONAL_LOCKS'], '0')
