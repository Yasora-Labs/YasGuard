import concurrent.futures
import hashlib
import os
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock
from pathlib import Path

from agentguard import Guard, Denied, scope, overlaps
from agentguard import _parse_git_status_z, _run_git_status_z, main as _main


def _init_git_repo(path):
    """Initialize a git repo at path with an initial commit."""
    subprocess.run(['git', 'init', '-q', str(path)], check=True, capture_output=True)
    subprocess.run(['git', '-C', str(path), 'config', 'user.email', 'test@example.com'], check=True, capture_output=True)
    subprocess.run(['git', '-C', str(path), 'config', 'user.name', 'Test'], check=True, capture_output=True)
    (path / 'README.md').write_text('initial')
    subprocess.run(['git', '-C', str(path), 'add', 'README.md'], check=True, capture_output=True)
    subprocess.run(['git', '-C', str(path), 'commit', '-qm', 'init'], check=True, capture_output=True)
    (path / 'src').mkdir(parents=True, exist_ok=True)


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'state.db'
        self.guard = Guard(self.path)
        self.git_path = Path(self.temp.name) / 'repo'
        self.git_path.mkdir()
        _init_git_repo(self.git_path)

    def tearDown(self):
        self.guard.close()
        self.temp.cleanup()

    # ---- existing baseline tests ----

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

    # ---- audit command tests ----

    def test_audit_clean_tree(self):
        """Audit with clean working tree and matching scope should pass."""
        self.guard.claim('A', 'one', ['src'])
        result = self.guard.audit('A', 'one', str(self.git_path))
        self.assertTrue(result['scope_match'])
        self.assertEqual(result['outside'], [])
        self.assertEqual(result['allowed'], [])

    def test_audit_staged_changes_inside_scope(self):
        """Audit should allow staged changes inside admitted scope."""
        self.guard.claim('A', 'one', ['src'])
        (self.git_path / 'src' / 'file.py').write_text('code')
        subprocess.run(['git', '-C', str(self.git_path), 'add', 'src/file.py'],
                       capture_output=True, check=True)
        result = self.guard.audit('A', 'one', str(self.git_path))
        self.assertTrue(result['scope_match'])
        self.assertIn('src/file.py', result['allowed'])
        self.assertEqual(result['outside'], [])

    def test_audit_staged_changes_outside_scope(self):
        """Audit should detect staged changes outside admitted scope."""
        self.guard.claim('A', 'one', ['src'])
        (self.git_path / 'outside.py').write_text('code')
        subprocess.run(['git', '-C', str(self.git_path), 'add', 'outside.py'],
                       capture_output=True, check=True)
        result = self.guard.audit('A', 'one', str(self.git_path))
        self.assertFalse(result['scope_match'])
        self.assertIn('outside.py', result['outside'])
        self.assertEqual(result['allowed'], [])

    def test_audit_unstaged_changes(self):
        """Audit should detect unstaged changes."""
        self.guard.claim('A', 'one', ['src'])
        (self.git_path / 'README.md').write_text('modified')
        result = self.guard.audit('A', 'one', str(self.git_path))
        self.assertFalse(result['scope_match'])
        self.assertIn('readme.md', result['outside'])

    def test_audit_untracked_inside_scope(self):
        """Audit should allow untracked files inside admitted scope."""
        self.guard.claim('A', 'one', ['src'])
        (self.git_path / 'src' / 'untracked.py').write_text('code')
        result = self.guard.audit('A', 'one', str(self.git_path))
        self.assertTrue(result['scope_match'])
        self.assertIn('src/untracked.py', result['allowed'])

    def test_audit_untracked_outside_scope(self):
        """Audit should detect untracked files outside admitted scope."""
        self.guard.claim('A', 'one', ['src'])
        (self.git_path / 'untracked.py').write_text('code')
        result = self.guard.audit('A', 'one', str(self.git_path))
        self.assertFalse(result['scope_match'])
        self.assertIn('untracked.py', result['outside'])

    def test_audit_spaced_filename(self):
        """Audit should handle filenames with spaces."""
        self.guard.claim('A', 'one', ['src'])
        (self.git_path / 'spaced file.py').write_text('code')
        subprocess.run(['git', '-C', str(self.git_path), 'add', 'spaced file.py'],
                       capture_output=True, check=True)
        result = self.guard.audit('A', 'one', str(self.git_path))
        self.assertFalse(result['scope_match'])
        self.assertIn('spaced file.py', result['outside'])

    def test_audit_renames_new_path_outside_scope(self):
        """Audit should detect renames where new path is outside scope."""
        self.guard.claim('A', 'one', ['src'])
        (self.git_path / 'src' / 'old.py').write_text('code')
        subprocess.run(['git', '-C', str(self.git_path), 'add', 'src/old.py'],
                       capture_output=True, check=True)
        subprocess.run(['git', '-C', str(self.git_path), 'commit', '-qm', 'add src/old.py'],
                       capture_output=True, check=True)
        subprocess.run(['git', '-C', str(self.git_path), 'mv', 'src/old.py', 'new.py'],
                       capture_output=True, check=True)
        result = self.guard.audit('A', 'one', str(self.git_path))
        self.assertFalse(result['scope_match'])
        self.assertIn('new.py', result['outside'])

    def test_audit_renames_inside_scope(self):
        """Audit should allow renames where new path is inside scope."""
        self.guard.claim('A', 'one', ['src'])
        (self.git_path / 'src' / 'old.py').write_text('code')
        subprocess.run(['git', '-C', str(self.git_path), 'add', 'src/old.py'],
                       capture_output=True, check=True)
        subprocess.run(['git', '-C', str(self.git_path), 'commit', '-qm', 'add src/old.py'],
                       capture_output=True, check=True)
        subprocess.run(['git', '-C', str(self.git_path), 'mv', 'src/old.py', 'src/new.py'],
                       capture_output=True, check=True)
        result = self.guard.audit('A', 'one', str(self.git_path))
        self.assertTrue(result['scope_match'])
        self.assertIn('src/new.py', result['allowed'])

    def test_audit_wrong_owner(self):
        """Audit should refuse when owner mismatch."""
        self.guard.claim('A', 'one', ['src'])
        with self.assertRaises(Denied):
            self.guard.audit('A', 'two', str(self.git_path))

    def test_audit_missing_task(self):
        """Audit should refuse when task not recorded."""
        with self.assertRaises(Denied):
            self.guard.audit('Z', 'one', str(self.git_path))

    def test_audit_inactive_task(self):
        """Audit should refuse when task is not active."""
        self.guard.claim('A', 'one', ['src'])
        self.guard.finish('A', 'one', 'completed', 'done')
        with self.assertRaises(Denied):
            self.guard.audit('A', 'one', str(self.git_path))

    def test_audit_not_git_repo(self):
        """Audit should refuse non-git directory."""
        self.guard.claim('A', 'one', ['src'])
        not_repo = Path(self.temp.name) / 'not_a_repo'
        not_repo.mkdir()
        with self.assertRaises(Denied):
            self.guard.audit('A', 'one', str(not_repo))

    def test_audit_non_toplevel_path(self):
        """Audit should refuse subdirectory path (not top-level root)."""
        self.guard.claim('A', 'one', ['src'])
        src_sub = self.git_path / 'src'
        with self.assertRaises(Denied):
            self.guard.audit('A', 'one', str(src_sub))

    def test_audit_child_scope_covered_by_parent(self):
        """Parent scope covers child paths."""
        self.guard.claim('A', 'one', ['src'])
        (self.git_path / 'src' / 'player.py').write_text('code')
        subprocess.run(['git', '-C', str(self.git_path), 'add', 'src/player.py'],
                       capture_output=True, check=True)
        result = self.guard.audit('A', 'one', str(self.git_path))
        self.assertTrue(result['scope_match'])
        self.assertIn('src/player.py', result['allowed'])

    def test_audit_child_scope_not_cover_parent(self):
        """Child scope does not cover parent paths."""
        self.guard.claim('A', 'one', ['src/player'])
        (self.git_path / 'src' / 'file.py').write_text('code')
        subprocess.run(['git', '-C', str(self.git_path), 'add', 'src/file.py'],
                       capture_output=True, check=True)
        result = self.guard.audit('A', 'one', str(self.git_path))
        self.assertFalse(result['scope_match'])
        self.assertIn('src/file.py', result['outside'])

    def test_audit_two_scopes(self):
        """Audit allows changes in either admitted scope."""
        self.guard.claim('A', 'one', ['src', 'docs'])
        (self.git_path / 'src' / 'a.py').write_text('code')
        d = self.git_path / 'docs'
        d.mkdir(exist_ok=True)
        (d / 'guide.md').write_text('# guide')
        subprocess.run(['git', '-C', str(self.git_path), 'add', 'src/a.py', 'docs/guide.md'],
                       capture_output=True, check=True)
        result = self.guard.audit('A', 'one', str(self.git_path))
        self.assertTrue(result['scope_match'])
        self.assertIn('src/a.py', result['allowed'])
        self.assertIn('docs/guide.md', result['allowed'])

    def test_audit_case_insensitive_path(self):
        """Audit path comparison is case-folded (consistent with scope())."""
        self.guard.claim('A', 'one', ['Src'])
        (self.git_path / 'src' / 'FILE.py').write_text('code')
        subprocess.run(['git', '-C', str(self.git_path), 'add', 'src/FILE.py'],
                       capture_output=True, check=True)
        result = self.guard.audit('A', 'one', str(self.git_path))
        self.assertTrue(result['scope_match'])
        self.assertIn('src/file.py', result['allowed'])

    def test_audit_missing_task_arg(self):
        """Audit should fail gracefully with missing task argument."""
        with self.assertRaises(SystemExit):
            _main(['audit'])

    # ---- parser fail-closed regressions ----

    def test_parse_empty_output(self):
        self.assertEqual(_parse_git_status_z(b''), [])

    def test_parse_malformed_truncated_header(self):
        with self.assertRaises(Denied):
            _parse_git_status_z(b'A ')

    def test_parse_malformed_missing_separator(self):
        with self.assertRaises(Denied):
            _parse_git_status_z(b'AXpath\x00')

    def test_parse_malformed_unterminated_path(self):
        with self.assertRaises(Denied):
            _parse_git_status_z(b'A path-without-nul')

    def test_parse_malformed_invalid_utf8(self):
        with self.assertRaises(Denied):
            _parse_git_status_z(b'A \xff\xfe\x00')

    def test_parse_malformed_empty_path(self):
        with self.assertRaises(Denied):
            _parse_git_status_z(b'A \x00')

    def test_parse_rename_destination_first_both_sides(self):
        # git -z porcelain v1 rename: "R  <dest>\0<src>\0" (status 'R ', sep ' ')
        self.assertEqual(
            _parse_git_status_z(b'R  new.py\x00old.py\x00'),
            ['old.py', 'new.py'],
        )

    def test_parse_malformed_rename_missing_source(self):
        with self.assertRaises(Denied):
            _parse_git_status_z(b'R  new.py\x00')

    def test_parse_trailing_slash_normalized(self):
        self.assertEqual(_parse_git_status_z(b'?? newdir/\x00'), ['newdir'])

    # ---- git invocation fail-closed regressions ----

    def test_audit_does_not_mutate_index(self):
        """Audit must leave .git/index byte-identical (no stat refresh)."""
        self.guard.claim('A', 'one', ['src'])
        (self.git_path / 'README.md').write_text('touched content')
        index = self.git_path / '.git' / 'index'
        before = hashlib.sha256(index.read_bytes()).hexdigest()
        self.guard.audit('A', 'one', str(self.git_path))
        after = hashlib.sha256(index.read_bytes()).hexdigest()
        self.assertEqual(before, after)

    def test_audit_timeout_fails_closed(self):
        """A git timeout must deny, not pass."""
        self.guard.claim('A', 'one', ['src'])
        with mock.patch('agentguard.subprocess.run',
                        side_effect=subprocess.TimeoutExpired(cmd='git', timeout=10)):
            with self.assertRaises(Denied):
                self.guard.audit('A', 'one', str(self.git_path))

    def test_audit_git_status_failure_fails_closed(self):
        """Nonzero git status must deny, not pass."""
        self.guard.claim('A', 'one', ['src'])
        fake = subprocess.CompletedProcess(args=[], returncode=128,
                                           stdout=b'', stderr=b'fatal: bad repo')
        with mock.patch('agentguard.subprocess.run', return_value=fake) as run:
            # first call is rev-parse; let it succeed, then status fails
            def fake_run(argv, **kw):
                if 'rev-parse' in argv:
                    return subprocess.CompletedProcess(
                        args=argv, returncode=0,
                        stdout=str(self.git_path) + '\n', stderr='')
                return fake
            run.side_effect = fake_run
            with self.assertRaises(Denied):
                self.guard.audit('A', 'one', str(self.git_path))

    def test_audit_missing_git_binary_fails_closed(self):
        self.guard.claim('A', 'one', ['src'])
        with mock.patch('agentguard.subprocess.run',
                        side_effect=FileNotFoundError('git')):
            with self.assertRaises(Denied):
                self.guard.audit('A', 'one', str(self.git_path))

    def test_audit_submodule_change_reported(self):
        """Submodule HEAD/content changes surface as outside paths."""
        sub_src = Path(self.temp.name) / 'subsrc'
        sub_src.mkdir()
        _init_git_repo(sub_src)
        subprocess.run(
            ['git', '-C', str(self.git_path), '-c', 'protocol.file.allow=always',
             'submodule', 'add', '-q', str(sub_src), 'sub'],
            capture_output=True, check=True)
        subprocess.run(['git', '-C', str(self.git_path), 'commit', '-qm', 'add submodule'],
                       capture_output=True, check=True)
        # Advance the submodule by one commit inside it
        inner = self.git_path / 'sub'
        (inner / 'bump.txt').write_text('v2')
        subprocess.run(['git', '-C', str(inner), 'add', 'bump.txt'],
                       capture_output=True, check=True)
        subprocess.run(['git', '-C', str(inner), 'config', 'user.email', 'test@example.com'],
                       capture_output=True, check=True)
        subprocess.run(['git', '-C', str(inner), 'config', 'user.name', 'Test'],
                       capture_output=True, check=True)
        subprocess.run(['git', '-C', str(inner), 'commit', '-qm', 'v2'],
                       capture_output=True, check=True)
        self.guard.claim('A', 'one', ['src'], )
        result = self.guard.audit('A', 'one', str(self.git_path))
        self.assertFalse(result['scope_match'])
        self.assertIn('sub', result['outside'])


if __name__ == '__main__':
    unittest.main()
