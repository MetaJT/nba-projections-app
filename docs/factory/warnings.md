# Warnings

Non-blocking findings from the reviewer. The TPM cuts cleanup tickets from this list and
removes the warnings it turned into tickets. A warning that keeps coming back is a sign
that a standard is missing or unclear.

| Ticket | File | Warning | Times seen |
| --- | --- | --- | --- |
| scaffold/01 | nba_bot/cli.py | The `return 0` path for `main([])` is the one uncovered line; it is out of scope for this ticket, but the no-argument behavior should be specified and tested when the subcommands arrive. Decided by the architect (R9, design section 4.10): `main([])` and `state` with no action print help to stderr and return 2. Kept by TPM (core, 2026-11-28): built in feature 3 with the first subcommand, so it goes into a feature 3 ticket; remove this row when that ticket is cut. | 1 |
| core/01 | .gitignore | The untracked `.claude/worktrees/` directory (TPM git worktrees) is not gitignored, so a local `ruff check .`, `ruff format --check .` or `git add -A` picks up another branch's checkout; add `.claude/worktrees/` to `.gitignore` (and so to Ruff's default `respect-gitignore` exclusion) in a later cleanup ticket. | 1 |
| core/01 | tests/functional/test_ci_workflow_criteria.py, tests/functional/test_ship_workflow_criteria.py, tests/e2e/test_scaffold_feature.py | The "load YAML and assert it is a dict" helper and the YAML 1.1 `on`-parses-as-`True` trigger lookup (`_triggers` / `_on`) are copied in three files and could be one shared helper in `tests/conftest.py`, as was done for the launcher loader. | 1 |
| core/01 | tests/functional/test_ship_workflow_criteria.py:207,247 | The key-term rewrites of the doc checks are loose: criterion 10 label timing passes if "before" and "first" appear anywhere in the section, and criterion 11 passes if "approval" and "apply" appear anywhere, so a doc that reverses the meaning would still pass; tighter terms (for example "before the first" and "human gate") would keep the intent without pinning whole sentences. | 1 |
| core/01 | tests/conftest.py, tests/functional/test_telemetry_criteria.py | `LAUNCHER_PATH` to `telemetry/run_claude.py` is now defined in both files; the telemetry test could import or reuse the conftest constant so the path lives in one place. | 1 |
| core/01 | tests/functional/test_scaffold_criteria.py:44, tests/functional/test_cleanup_tooling_criteria.py | The exact dev-dependency list is pinned by hand in two validator files (and the full pinned versions in the second), so every future dev package or version bump must edit both; one of them could derive the expected list instead of hard-coding it. | 1 |
