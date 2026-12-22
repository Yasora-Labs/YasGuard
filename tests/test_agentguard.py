import concurrent.futures
import contextlib
import hashlib
import io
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

    # ---- Stage 1: identity, leases, fencing tokens, append-only events, committed-diff & symlink audits ----

    def test_claim_records_repo_worktree_branch_and_repo_isolation(self):
        wt_path = Path(self.temp.name) / 'wt-feature'
        subprocess.run(
            ['git', '-C', str(self.git_path), 'worktree', 'add', '-q', '-b', 'feat-ui', str(wt_path)],
            check=True, capture_output=True,
        )
        res = self.guard.claim('T1', 'agent-a', ['src/ui'], repo_path=str(wt_path))
        self.assertEqual(Path(res['repo_root']).resolve(), self.git_path.resolve())
        self.assertEqual(Path(res['worktree_path']).resolve(), wt_path.resolve())
        self.assertEqual(res['branch'], 'feat-ui')
        self.assertEqual(res['fencing_token'], 1)

        # Same repo_root across main checkout still rejects overlapping scope
        with self.assertRaises(Denied):
            self.guard.claim('T2', 'agent-b', ['src/ui/btn.py'], repo_path=str(self.git_path))

        # A different repository can claim the same relative path
        other_repo = Path(self.temp.name) / 'other_repo'
        other_repo.mkdir()
        _init_git_repo(other_repo)
        res2 = self.guard.claim('T3', 'agent-b', ['src/ui'], repo_path=str(other_repo))
        self.assertEqual(res2['fencing_token'], 2)

    def test_lease_heartbeat_and_renew(self):
        claimed = self.guard.claim('L1', 'agent-a', ['src'], lease_seconds=5)
        token = claimed['fencing_token']
        self.assertTrue(claimed['lease_expires_at'])
        hb = self.guard.heartbeat('L1', 'agent-a', fencing_token=token)
        self.assertEqual(hb['fencing_token'], token)
        renewed = self.guard.renew('L1', 'agent-a', 30, fencing_token=token)
        self.assertGreater(renewed['lease_expires_at'], claimed['lease_expires_at'])
        actions = [e['action'] for e in self.guard.history()]
        self.assertEqual(actions, ['claimed', 'heartbeat', 'renew'])

    def test_no_auto_release_without_lease_expiry(self):
        self.guard.claim('L2', 'agent-a', ['src'])
        with self.assertRaises(Denied):
            self.guard.reclaim('L2', 'agent-b', reason='try steal')

    def test_reclaim_before_expiry_denied(self):
        self.guard.claim('L3', 'agent-a', ['src'], lease_seconds=60)
        with self.assertRaises(Denied):
            self.guard.reclaim('L3', 'agent-b', reason='too early')

    def test_crash_recovery_stale_reclaim_and_fencing_token_rejection(self):
        claimed = self.guard.claim('L4', 'agent-a', ['src'], lease_seconds=0.05)
        old_token = claimed['fencing_token']
        time.sleep(0.08)

        # Expired lease blocks heartbeat/renew/receipt for old writer
        with self.assertRaises(Denied):
            self.guard.heartbeat('L4', 'agent-a', fencing_token=old_token)
        with self.assertRaises(Denied):
            self.guard.renew('L4', 'agent-a', 10, fencing_token=old_token)

        reclaimed = self.guard.reclaim('L4', 'agent-b', lease_seconds=30, reason='agent-a crashed')
        new_token = reclaimed['fencing_token']
        self.assertGreater(new_token, old_token)
        self.assertEqual(reclaimed['owner'], 'agent-b')

        # Stale token writes are rejected even if caller passes old token
        for fn in (
            lambda: self.guard.heartbeat('L4', 'agent-a', fencing_token=old_token),
            lambda: self.guard.heartbeat('L4', 'agent-b', fencing_token=old_token),
            lambda: self.guard.renew('L4', 'agent-b', 10, fencing_token=old_token),
            lambda: self.guard.finish('L4', 'agent-b', 'completed', 'done', fencing_token=old_token),
            lambda: self.guard.release('L4', 'agent-b', 'stop', fencing_token=old_token),
            lambda: self.guard.record_test_receipt('L4', 'agent-b', 'pytest', 0, 'ok', fencing_token=old_token),
            lambda: self.guard.audit('L4', 'agent-b', str(self.git_path), fencing_token=old_token),
        ):
            with self.assertRaises(Denied):
                fn()

        # New owner with new_token succeeds
        self.guard.heartbeat('L4', 'agent-b', fencing_token=new_token)
        self.guard.finish('L4', 'agent-b', 'completed', 'recovered and verified', fencing_token=new_token)
        actions = [e['action'] for e in self.guard.history()]
        self.assertEqual(actions, ['claimed', 'stale-reclaim', 'heartbeat', 'completed'])

    def test_concurrent_multiprocess_claim_and_reclaim_contention(self):
        script = Path(__file__).resolve().parent.parent / 'agentguard.py'
        # 6 concurrent processes race to claim the same scope
        procs = [
            subprocess.Popen(
                [os.sys.executable, str(script), '--db', str(self.path),
                 'claim', f'MP-{i}', '--owner', f'proc-{i}', '--scope', 'src/shared',
                 '--lease-seconds', '0.05'],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            for i in range(6)
        ]
        codes = [p.wait(timeout=15) for p in procs]
        for p in procs:
            p.stdout.close()
            p.stderr.close()
        self.assertEqual(codes.count(0), 1)
        self.assertEqual(codes.count(2), 5)

        winner = self.guard.tasks()[0]['id']
        time.sleep(0.08)

        # 6 concurrent processes race to reclaim the expired lease
        reclaim_procs = [
            subprocess.Popen(
                [os.sys.executable, str(script), '--db', str(self.path),
                 'reclaim', winner, '--owner', f'rescuer-{i}',
                 '--reason', 'heartbeat missed', '--lease-seconds', '30'],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            for i in range(6)
        ]
        rcodes = [p.wait(timeout=15) for p in reclaim_procs]
        for p in reclaim_procs:
            p.stdout.close()
            p.stderr.close()
        self.assertEqual(rcodes.count(0), 1)
        self.assertEqual(rcodes.count(2), 5)
        task_row = self.guard.tasks()[0]
        self.assertEqual(task_row['fencing_token'], 2)
        self.assertTrue(task_row['owner'].startswith('rescuer-'))

    def test_append_only_events_rejects_update_and_delete(self):
        import sqlite3
        self.guard.claim('E1', 'agent-a', ['src'])
        with self.assertRaises(sqlite3.DatabaseError):
            self.guard.db.execute("UPDATE events SET detail='tampered' WHERE sequence=1")
        with self.assertRaises(sqlite3.DatabaseError):
            self.guard.db.execute("DELETE FROM events WHERE sequence=1")

    def test_test_receipt_checksum_and_tamper_detection(self):
        claimed = self.guard.claim('R1', 'agent-a', ['src'])
        rec = self.guard.record_test_receipt(
            'R1', 'agent-a', 'python3 -m unittest', 0, '44 tests ok',
            fencing_token=claimed['fencing_token'],
        )
        verified = self.guard.verify_test_receipt(rec['sequence'])
        self.assertTrue(verified['valid'])
        self.assertEqual(verified['checksum'], rec['checksum'])
        self.assertTrue(verified['receipt']['passed'])

        # Simulate external tampering by bypassing trigger in a fresh raw connection
        import sqlite3
        raw = sqlite3.connect(self.path)
        try:
            raw.execute('DROP TRIGGER events_no_update')
            raw.execute("UPDATE events SET checksum=? WHERE sequence=?", ('0' * 64, rec['sequence']))
            raw.commit()
        finally:
            raw.close()
        tampered = self.guard.verify_test_receipt(rec['sequence'])
        self.assertFalse(tampered['valid'])

    def test_release_and_unauthorized_transitions(self):
        self.guard.claim('U1', 'agent-a', ['src'])
        with self.assertRaises(Denied):
            self.guard.heartbeat('U1', 'agent-b')
        with self.assertRaises(Denied):
            self.guard.renew('U1', 'agent-b', 10)
        with self.assertRaises(Denied):
            self.guard.release('U1', 'agent-b', 'steal')
        with self.assertRaises(Denied):
            self.guard.record_test_receipt('U1', 'agent-b', 'pytest', 0, 'ok')

        rel = self.guard.release('U1', 'agent-a', 'handing off cleanly')
        self.assertEqual(rel['state'], 'abandoned')
        self.assertEqual([e['action'] for e in self.guard.history()], ['claimed', 'release'])

        # Inactive task cannot be heartbeated, renewed, released, or reclaimed
        with self.assertRaises(Denied):
            self.guard.heartbeat('U1', 'agent-a')
        with self.assertRaises(Denied):
            self.guard.reclaim('U1', 'agent-b', reason='closed')

    def test_audit_committed_diff_inside_and_outside_scope(self):
        (self.git_path / 'src' / 'ok.py').write_text('x = 1\n')
        subprocess.run(['git', '-C', str(self.git_path), 'add', 'src/ok.py'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(self.git_path), 'commit', '-qm', 'in-scope'], check=True, capture_output=True)

        self.guard.claim('D1', 'agent-a', ['src'])
        ok_res = self.guard.audit('D1', 'agent-a', str(self.git_path), diff_range='HEAD~1..HEAD')
        self.assertTrue(ok_res['scope_match'])
        self.assertEqual(ok_res['allowed'], ['src/ok.py'])
        self.assertEqual(ok_res['outside'], [])

        (self.git_path / 'README.md').write_text('outside edit\n')
        subprocess.run(['git', '-C', str(self.git_path), 'add', 'README.md'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(self.git_path), 'commit', '-qm', 'out-of-scope'], check=True, capture_output=True)

        bad_res = self.guard.audit('D1', 'agent-a', str(self.git_path), diff_range='HEAD~1..HEAD')
        self.assertFalse(bad_res['scope_match'])
        self.assertEqual(bad_res['outside'], ['readme.md'])

        # Flag injection in diff_range must fail closed
        with self.assertRaises(Denied):
            self.guard.audit('D1', 'agent-a', str(self.git_path), diff_range='--output=/tmp/x')

    def test_audit_committed_diff_rename_and_symlink_edges(self):
        (self.git_path / 'src' / 'a.py').write_text('a = 1\n')
        subprocess.run(['git', '-C', str(self.git_path), 'add', 'src/a.py'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(self.git_path), 'commit', '-qm', 'add a'], check=True, capture_output=True)

        # Rename from src/a.py to docs/a.py (crosses out of src scope)
        (self.git_path / 'docs').mkdir()
        subprocess.run(['git', '-C', str(self.git_path), 'mv', 'src/a.py', 'docs/a.py'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(self.git_path), 'commit', '-qm', 'move out'], check=True, capture_output=True)

        self.guard.claim('D2', 'agent-a', ['src'])
        res_rename = self.guard.audit('D2', 'agent-a', str(self.git_path), diff_range='HEAD~1..HEAD')
        self.assertFalse(res_rename['scope_match'])
        self.assertIn('docs/a.py', res_rename['outside'])
        self.assertIn('src/a.py', res_rename['allowed'])

        # Committed symlink inside src pointing outside scope
        os.symlink('../README.md', self.git_path / 'src' / 'escape_link')
        subprocess.run(['git', '-C', str(self.git_path), 'add', 'src/escape_link'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(self.git_path), 'commit', '-qm', 'bad symlink'], check=True, capture_output=True)

        res_sym = self.guard.audit('D2', 'agent-a', str(self.git_path), diff_range='HEAD~1..HEAD')
        self.assertFalse(res_sym['scope_match'])
        self.assertIn('src/escape_link', res_sym['outside'])

    def test_audit_working_tree_symlink_edges(self):
        self.guard.claim('S1', 'agent-a', ['src'])
        (self.git_path / 'src' / 'target.py').write_text('ok = True\n')
        os.symlink('target.py', self.git_path / 'src' / 'good_link')
        ok_res = self.guard.audit('S1', 'agent-a', str(self.git_path))
        self.assertTrue(ok_res['scope_match'])

        # Symlink inside scope pointing outside scope
        os.symlink('../README.md', self.git_path / 'src' / 'bad_link')
        bad_res = self.guard.audit('S1', 'agent-a', str(self.git_path))
        self.assertFalse(bad_res['scope_match'])
        self.assertIn('src/bad_link', bad_res['outside'])

    def test_schema_migration_from_legacy_db(self):
        import sqlite3
        legacy_path = Path(self.temp.name) / 'legacy.db'
        conn = sqlite3.connect(legacy_path)
        conn.execute('''CREATE TABLE tasks (
            id TEXT PRIMARY KEY, owner TEXT NOT NULL, scopes TEXT NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('active','completed','abandoned')),
            created TEXT NOT NULL, updated TEXT NOT NULL, evidence TEXT NOT NULL)''')
        conn.execute('''CREATE TABLE events (
            sequence INTEGER PRIMARY KEY, task TEXT NOT NULL, action TEXT NOT NULL,
            owner TEXT NOT NULL, time TEXT NOT NULL, detail TEXT NOT NULL)''')
        conn.execute("INSERT INTO tasks VALUES ('OLD-1','one','[\"src\"]','active','2026-01-01','2026-01-01','')")
        conn.commit()
        conn.close()

        g = Guard(legacy_path)
        try:
            tasks = g.tasks()
            self.assertEqual(len(tasks), 1)
            self.assertEqual(tasks[0]['fencing_token'], 1)
            self.assertEqual(tasks[0]['depends_on'], [])
            self.assertFalse(tasks[0]['requires_review'])
            res = g.claim('NEW-1', 'two', ['docs'], lease_seconds=10)
            self.assertEqual(res['fencing_token'], 2)
        finally:
            g.close()

    def test_task_dependencies_gate_claim_until_completed(self):
        with self.assertRaises(Denied):
            self.guard.claim('T2', 'two', ['docs'], depends_on=['MISSING'])

        self.guard.claim('T1', 'one', ['src'])
        with self.assertRaises(Denied):
            self.guard.claim('T1', 'one', ['docs'], depends_on=['T1'])
        with self.assertRaises(Denied):
            self.guard.claim('T2', 'two', ['docs'], depends_on=['T1'])

        self.guard.finish('T1', 'one', 'completed', 'unit tests passed')
        res = self.guard.claim('T2', 'two', ['docs'], depends_on=['T1'])
        self.assertEqual(res['depends_on'], ['T1'])

        self.guard.claim('T3', 'three', ['tests'])
        self.guard.release('T3', 'three', 'dropped')
        with self.assertRaises(Denied):
            self.guard.claim('T4', 'four', ['scripts'], depends_on=['T3'])

    def test_independent_review_gate_and_self_acceptance_denied(self):
        self.guard.claim('R1', 'author-a', ['src'], requires_review=True)
        self.guard.finish('R1', 'author-a', 'completed', 'ready for review')

        # Dependent task blocked until independent review accepts
        with self.assertRaises(Denied):
            self.guard.claim('R2', 'author-b', ['docs'], depends_on=['R1'])

        # Self-acceptance is denied when independent review is required
        with self.assertRaises(Denied):
            self.guard.review('R1', 'author-a', 'accepted', 'self lgtm')

        # Rejection keeps dependent tasks blocked
        rej = self.guard.review('R1', 'reviewer-b', 'rejected', 'missing edge case')
        self.assertEqual(rej['review_status'], 'rejected')
        with self.assertRaises(Denied):
            self.guard.claim('R2', 'author-b', ['docs'], depends_on=['R1'])

        # Independent acceptance unblocks dependent task
        acc = self.guard.review('R1', 'reviewer-b', 'accepted', 'verified fix')
        self.assertEqual(acc['review_status'], 'accepted')
        res = self.guard.claim('R2', 'author-b', ['docs'], depends_on=['R1'])
        self.assertEqual(res['depends_on'], ['R1'])

    def test_structured_handover_and_cli_flow(self):
        c1 = self.guard.claim('H1', 'worker-a', ['src'], requires_review=True)
        rec = self.guard.record_test_receipt(
            'H1', 'worker-a', 'python3 -m unittest', 0, 'all 62 tests passed',
            fencing_token=c1['fencing_token'],
        )
        with self.assertRaises(Denied):
            self.guard.handover(
                'H1', 'worker-a', 'worker-b', 'bad sha',
                commit_sha='not-a-sha', test_receipt_seq=rec['sequence'],
            )
        with self.assertRaises(Denied):
            self.guard.handover(
                'H1', 'worker-a', 'worker-b', 'outside scope',
                commit_sha='abc1234', scope_paths=['docs'], test_receipt_seq=rec['sequence'],
            )
        with self.assertRaises(Denied):
            self.guard.handover(
                'H1', 'worker-b', 'worker-c', 'wrong owner',
                commit_sha='abc1234',
            )

        ho = self.guard.handover(
            'H1', 'worker-a', 'reviewer-b', 'ready for independent review',
            commit_sha='6d906dd', scope_paths=['src'], test_receipt_seq=rec['sequence'],
            fencing_token=c1['fencing_token'],
        )
        self.assertEqual(ho['to_owner'], 'reviewer-b')
        self.assertEqual(ho['commit_sha'], '6d906dd')
        self.assertEqual(ho['test_receipt_sequence'], rec['sequence'])
        self.assertEqual(len(ho['checksum']), 64)

        # CLI smoke for claim --depends-on / handover / review
        db_cli = Path(self.temp.name) / 'cli-coord.sqlite3'
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = _main([
                '--db', str(db_cli), 'claim', 'CLI-1',
                '--owner', 'alice', '--scope', 'src', '--requires-review',
            ])
        self.assertEqual(rc, 0)
        with contextlib.redirect_stdout(io.StringIO()):
            rc = _main([
                '--db', str(db_cli), 'handover', 'CLI-1',
                '--from-owner', 'alice', '--to-owner', 'bob',
                '--summary', 'handoff to reviewer', '--commit', 'cc56576',
            ])
            self.assertEqual(rc, 0)
            rc = _main([
                '--db', str(db_cli), 'complete', 'CLI-1',
                '--owner', 'alice', '--evidence', 'done',
            ])
            self.assertEqual(rc, 0)
        with contextlib.redirect_stderr(io.StringIO()):
            rc_self = _main([
                '--db', str(db_cli), 'review', 'CLI-1',
                '--reviewer', 'alice', '--decision', 'accepted', '--notes', 'self',
            ])
            self.assertEqual(rc_self, 2)
        with contextlib.redirect_stdout(io.StringIO()):
            rc_rev = _main([
                '--db', str(db_cli), 'review', 'CLI-1',
                '--reviewer', 'bob', '--decision', 'accepted', '--notes', 'lgtm',
            ])
            self.assertEqual(rc_rev, 0)
            rc_dep = _main([
                '--db', str(db_cli), 'claim', 'CLI-2',
                '--owner', 'carol', '--scope', 'docs', '--depends-on', 'CLI-1',
            ])
            self.assertEqual(rc_dep, 0)

    def test_cross_platform_path_normalization_and_case_collisions(self):
        # Windows drive letters, UNC paths, backslashes, leading slash, dot segments
        bad_paths = [
            'C:\\repo\\src',
            'C:/repo/src',
            '\\\\server\\share\\file',
            'src\\ui\\button.py',
            '/src/ui',
            'src/../secrets',
            'src/./file.py',
            'src\nfile.py',
            '',
        ]
        for bad in bad_paths:
            with self.subTest(bad=bad), self.assertRaises(Denied):
                scope(bad)

        self.assertEqual(scope('Src/UI/'), 'src/ui')
        self.guard.claim('CP-1', 'win-agent', ['Src/UI/Components/'])
        with self.assertRaises(Denied):
            self.guard.claim('CP-2', 'linux-agent', ['src/ui/components/Button.tsx'])

    def test_symlink_escape_and_rename_edge_cases_across_worktree(self):
        self.guard.claim('SYM-1', 'agent-a', ['src'])
        (self.git_path / 'src' / 'nested').mkdir(parents=True, exist_ok=True)
        (self.git_path / 'src' / 'nested' / 'mod.py').write_text('x = 1\n')
        # Rename from inside scope to outside scope in working tree
        (self.git_path / 'outside.py').write_text('x = 1\n')
        subprocess.run(['git', '-C', str(self.git_path), 'add', 'src/nested/mod.py'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(self.git_path), 'commit', '-qm', 'add nested'], check=True, capture_output=True)
        (self.git_path / 'docs').mkdir(exist_ok=True)
        subprocess.run(['git', '-C', str(self.git_path), 'mv', 'src/nested/mod.py', 'docs/mod.py'], check=True, capture_output=True)

        res_mv = self.guard.audit('SYM-1', 'agent-a', str(self.git_path))
        self.assertFalse(res_mv['scope_match'])
        self.assertIn('docs/mod.py', res_mv['outside'])
        self.assertIn('src/nested/mod.py', res_mv['allowed'])

        # Symlinked directory inside scope pointing outside scope
        subprocess.run(['git', '-C', str(self.git_path), 'reset', '--hard', '-q', 'HEAD'], check=True, capture_output=True)
        os.symlink('../../outside_dir', self.git_path / 'src' / 'escape_dir')
        res_dir = self.guard.audit('SYM-1', 'agent-a', str(self.git_path))
        self.assertFalse(res_dir['scope_match'])
        self.assertIn('src/escape_dir', res_dir['outside'])


if __name__ == '__main__':
    unittest.main()
