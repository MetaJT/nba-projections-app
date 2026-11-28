# Warnings

Non-blocking findings from the reviewer. The TPM cuts cleanup tickets from this list and
removes the warnings it turned into tickets. A warning that keeps coming back is a sign
that a standard is missing or unclear.

| Ticket | File | Warning | Times seen |
| --- | --- | --- | --- |
| scaffold/01 | pyproject.toml | `extend-exclude = ["docs"]` removes all of `docs/` from Ruff lint and format to dodge Ruff 0.17 Markdown formatting; a narrower exclusion (for example `"*.md"` under `[tool.ruff.format]`) would keep the intent clearer, and the design's section 5 tool config does not record the setting. | 1 |
| scaffold/01 | tests/conftest.py | The network block patches only `socket.socket.connect`, as the design specifies, so `connect_ex` and UDP `sendto` are not blocked; worth hardening before provider code lands. | 1 |
| scaffold/01 | tests/functional/test_scaffold_criteria.py | `test_criterion_3_version_defined_once` passes whatever pyproject holds (`"version" not in project or project["version"]` is always true); it should check `"version"` is in `project.dynamic` and `importlib.metadata.version("nba-bot") == nba_bot.__version__`. Resolved in round 2 (df0f1ec); TPM can drop this row. | 1 |
| scaffold/01 | nba_bot/cli.py | The `return 0` path for `main([])` is the one uncovered line; it is out of scope for this ticket, but the no-argument behavior should be specified and tested when the subcommands arrive. | 1 |
| scaffold/01 | tests/functional/test_scaffold_criteria.py | `test_criterion_9_static_gates` runs ruff and mypy inside pytest, which will duplicate CI gates 1 and 2 once ci.yml lands (ticket 02); consider removing or marking it once the real gates exist. Seen again in scaffold/02: the validator kept it with a comment giving the reason (it is the named test for scaffold/01 criterion 9 and gives the same result locally); the reviewer accepts that, so this is resolved and the TPM can drop this row. | 2 |
| scaffold/02 | .github/workflows/ci.yml | Step names number the gates 1 to 5 (lint, format, types, tests and coverage as "Gates 4 and 5"), but docs/standards/testing.md and design section 2.6 number them 1 to 4 (1 lint and format, 2 mypy, 3 pytest, 4 coverage); rename the steps to the standard's numbers, and fix the comment in tests/functional/test_scaffold_criteria.py (line 94, "CI gates 1-3") to say gates 1-2 at the same time. | 1 |
| scaffold/02 | .github/workflows/ci.yml | `actions/checkout@v4` and `actions/setup-python@v5` target Node.js 20, and the CI run (job 141127784924) carries GitHub's Node 20 deprecation annotation; bump both to their current major versions before the runners drop Node 20. | 1 |
| scaffold/02 | .github/workflows/ci.yml | The workflow sets no `permissions:` block, so `GITHUB_TOKEN` gets the repository default; `permissions: contents: read` would keep the gate least-privilege, since it uses no write access. | 1 |
| scaffold/02 | tests/functional/test_ci_workflow_criteria.py | The hand-written indentation YAML parser is acceptable for ci.yml (stdlib only, typed, and it fails loudly on syntax it does not support), but it should not be extended for ship.yml or the other workflows; if more workflow tests are needed (ticket 03), the architect should propose `pyyaml` as a dev dependency for Jordan's approval and replace the parser. | 1 |
