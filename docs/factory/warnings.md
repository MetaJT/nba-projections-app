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
| scaffold/01 | tests/functional/test_scaffold_criteria.py | `test_criterion_9_static_gates` runs ruff and mypy inside pytest, which will duplicate CI gates 1 and 2 once ci.yml lands (ticket 02); consider removing or marking it once the real gates exist. | 1 |
