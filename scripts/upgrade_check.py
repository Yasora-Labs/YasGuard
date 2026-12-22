#!/usr/bin/env python3
"""Upgrade check: old wheel writes a ledger, new wheel (built from the working tree) must read it,
back it up, accept new claims and keep history. Usage: upgrade_check.py <old-git-ref>"""
import subprocess, sys, tempfile, venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(*a, cwd=None):
    r = subprocess.run(a, cwd=cwd, capture_output=True, text=True)
    assert r.returncode == 0, (a, r.stdout, r.stderr)
    return r.stdout


def vpy(d):
    return next(p for p in (d / 'bin' / 'python', d / 'Scripts' / 'python.exe') if p.exists())


def build(src, out):
    run(sys.executable, '-m', 'pip', 'wheel', '--no-deps', '-q', '-w', str(out), str(src))
    return next(out.glob('yasguard-*.whl'))


def main(old_ref):
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        old_src = t / 'old'
        old_src.mkdir()
        run('git', 'worktree', 'add', '--detach', str(old_src / 'src'), old_ref, cwd=ROOT)
        try:
            old_whl = build(old_src / 'src', t / 'oldw')
        finally:
            run('git', 'worktree', 'remove', '--force', str(old_src / 'src'), cwd=ROOT)
        new_whl = build(ROOT, t / 'neww')
        venv.create(t / 'v', with_pip=True)
        py, db = str(vpy(t / 'v')), str(t / 'ledger.sqlite3')
        cli = lambda *a: run(py, '-c', 'import sys,agentguard;sys.exit(agentguard.main(sys.argv[1:]))', '--db', db, *a)
        run(py, '-m', 'pip', 'install', '-q', str(old_whl))
        cli('claim', 'U1', '--owner', 'a', '--scope', 'src', '--lease-seconds', '600')
        cli('claim', 'U2', '--owner', 'b', '--scope', 'docs')
        run(py, '-m', 'pip', 'install', '-q', '--force-reinstall', '--no-deps', str(new_whl))
        assert '"integrity": "ok"' in cli('check'), 'check'
        assert 'U1' in cli('status') and 'U2' in cli('status')
        cli('backup', str(t / 'bak.sqlite3'))
        cli('claim', 'U3', '--owner', 'c', '--scope', 'api')
        assert '"claimed"' in cli('history')
        print(f'PASS upgrade {old_ref} -> working tree (old {old_whl.name}, new {new_whl.name})')


if __name__ == '__main__':
    main(sys.argv[1])
