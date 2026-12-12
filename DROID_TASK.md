# Factory Droid implementation task

Add a substantive new feature to the working baseline: `audit TASK --owner OWNER --repo REPO`, which checks the local Git working tree for changes outside the active task's admitted scopes. This is a read-only advisory check, not an OS sandbox or proof that a particular agent wrote a file.

Acceptance criteria:

1. Require an active task and matching recorded owner. Refuse missing/non-Git repository paths and failed or timed-out Git commands; do not silently pass. Use only a local Git subprocess, no shell, and explicit timeout. Require the supplied repository path to be its actual top-level root.
2. Read machine-readable Git status with NUL separators, handling staged, unstaged and untracked paths, including spaces and renames (both source and destination). Treat unexpected or malformed output and unsupported submodule states conservatively. Do not traverse or read arbitrary tracked file contents.
3. Compare each changed path against normalized admitted scopes, with segment-aware containment (a parent directory may cover a child, but a claimed child does not cover its parent). Report allowed and outside paths as JSON; exit nonzero if any outside path exists. Do not mutate the ledger, Git index or working tree. Clearly document that other agents' changes in a shared checkout may be reported; recommend isolated clean worktrees for per-agent audits and a shared ledger outside those worktrees if used together.
4. Add reproducible tests using temporary Git repositories with local per-repo identity settings. Cover clean tree, staged/unstaged/untracked changes, outside scope, spaced filenames, renames, wrong owner, missing task and Git errors. No global Git changes. Preserve all baseline tests.
5. Update README with the command, practical workflow, limits and exact tests. Run `python3 -m unittest discover -s tests -v` and a real local demonstration. Produce a concise evidence summary: selected model/provider as shown, actual changed files, exact commands, test counts and failures, limitations. Do not invent token counts or timings. Do not publish, push or create a remote. The owner will review the actual diff and session evidence.

Do the implementation yourself in Factory Droid, rather than only reviewing or rewriting this brief. Stop if the session requires paid credits or access outside the isolated project. No synthetic usage tests.
