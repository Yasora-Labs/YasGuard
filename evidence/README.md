# Provenance and submission checklist

## Baseline

Prepared by ChatGPT, not Factory Droid. `baseline-tests.txt` contains the actual local baseline unittest run. Its concurrency check uses eight independent SQLite connections and asserts exactly one overlapping claimant succeeds. No external API or paid inference was invoked by the project.

## Pending Droid contribution

The owner must first authenticate Factory Free and explicitly select an authorized connected ChatGPT model. Implement the work in `DROID_TASK.md` in an isolated local checkout. Preserve the baseline Git commit, actual subsequent Droid diff, local test output and a redacted screenshot or transcript excerpt showing the Droid session and result. Record the observed model and provider, Droid version, and test results. Never include account emails, auth URLs, tokens, private paths or unrelated repositories in evidence. Do not share the full session automatically.

## Publication gate

Review code, evidence and proposed MIT license. Confirm tests pass; review staged files for secrets; confirm a public repository and its destination with the owner. Only after explicit publication approval, publish and submit the real public URL to the Guild. No placeholder links or invented metrics.
