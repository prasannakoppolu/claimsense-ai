# CLAUDE.md — working rules for this repository

## Git workflow (required)
- **Never push directly to `main`.** Every change goes on a new branch and is proposed as a pull request against `main`.
- Branch names: `<type>/<short-description>`, e.g. `docs/milestone-3-runbook`, `feat/coverage-agent`, `fix/citation-verifier`.
- Open the PR with a clear title and a description of what changed and how it was verified (tests, validators, rendered output).
- **Do not merge PRs.** The repository owner reviews and merges them manually.
- Do not force-push, rewrite history on `main`, or delete branches you did not create.

## Before opening a PR
Run the checks and report the results in the PR description:
```
ruff check src tests scripts && ruff format --check src tests scripts
python scripts/validate_evals.py
pytest
```
(`make check` runs all three.)

## Project constraints (fixed, from the capstone brief)
1. Deterministic operations (identity, access control, policy dates, money) are implemented in code, never delegated to a model.
2. Model judgment is always cited; citations are verified in code against what was actually retrieved.
3. Synthetic data only. Never add production or personally identifiable data.

Architectural decisions are recorded in `DECISIONS.md` (append-only, dated).
