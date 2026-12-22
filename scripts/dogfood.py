#!/usr/bin/env python3
"""Reproducible multi-worker dogfood: 3 git worktrees, 1 shared ledger, conflict + crash + review gate."""
import subprocess, sys, tempfile, time
from pathlib import Path

CLI = [sys.executable, str(Path(__file__).resolve().parent.parent / 'agentguard.py')]


def sh(*a, cwd=None, ok=True):
    r = subprocess.run(a, cwd=cwd, capture_output=True, text=True)
    assert (r.returncode == 0) == ok, (a, r.returncode, r.stdout, r.stderr)
    return r


def main():
    with tempfile.TemporaryDirectory() as t:
        t = Path(t).resolve()
        main_repo = t / 'main'
        sh('git', 'init', '-q', str(main_repo))
        for k, v in (('user.email', 'd@example.com'), ('user.name', 'dogfood')):
            sh('git', 'config', k, v, cwd=main_repo)
        for d in ('api', 'ui', 'docs'):
            (main_repo / d).mkdir()
            (main_repo / d / 'f.txt').write_text(d)
        sh('git', 'add', '.', cwd=main_repo)
        sh('git', 'commit', '-qm', 'init', cwd=main_repo)
        wt = {}
        for n in ('alice', 'bob', 'carol'):
            wt[n] = t / n
            sh('git', 'worktree', 'add', '-q', str(wt[n]), '-b', n, cwd=main_repo)
        db = str(t / 'ledger.sqlite3')
        g = lambda *a, ok=True, **k: sh(*CLI, '--db', db, *a, ok=ok, **k)

        g('claim', 'api', '--owner', 'alice', '--scope', 'api', '--repo', str(wt['alice']), '--requires-review')
        g('claim', 'ui', '--owner', 'bob', '--scope', 'ui', '--repo', str(wt['bob']), '--lease-seconds', '0.2')
        g('claim', 'api2', '--owner', 'carol', '--scope', 'api/v2', '--repo', str(wt['carol']), ok=False)  # overlap denied
        g('claim', 'docs', '--owner', 'carol', '--scope', 'docs', '--repo', str(wt['carol']), '--depends-on', 'api', ok=False)  # api not completed yet
        print('PASS overlap + dependency gates')
        (wt['alice'] / 'api' / 'new.txt').write_text('x')
        (wt['alice'] / 'ui' / 'oops.txt').write_text('x')
        g('audit', 'api', '--owner', 'alice', '--repo', str(wt['alice']), ok=False)  # out-of-scope write caught
        (wt['alice'] / 'ui' / 'oops.txt').unlink()
        g('audit', 'api', '--owner', 'alice', '--repo', str(wt['alice']))
        print('PASS scope audit')
        time.sleep(0.4)  # bob "crashes": lease expires
        g('reclaim', 'ui', '--owner', 'carol', '--lease-seconds', '60', '--repo', str(wt['carol']))
        g('heartbeat', 'ui', '--owner', 'bob', '--fencing-token', '2', ok=False)
        print('PASS crash recovery + fencing')
        g('complete', 'api', '--owner', 'alice', '--evidence', 'done')
        g('claim', 'docs', '--owner', 'carol', '--scope', 'docs', '--repo', str(wt['carol']), '--depends-on', 'api', ok=False)  # unreviewed
        g('review', 'api', '--reviewer', 'alice', '--decision', 'accepted', '--notes', 'self', ok=False)
        g('review', 'api', '--reviewer', 'bob', '--decision', 'accepted', '--notes', 'lgtm')
        g('claim', 'docs', '--owner', 'carol', '--scope', 'docs', '--repo', str(wt['carol']), '--depends-on', 'api')
        print('PASS review gate + dependency released')
        print(g('status', '--table').stdout)


if __name__ == '__main__':
    main()
