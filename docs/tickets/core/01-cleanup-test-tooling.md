# 01: Cleanup: pyyaml in the YAML tests, network block hardening, narrower Ruff exclude

**Feature:** core
**Status:** merged (PR #7)

> **Cleanup ticket** cut from docs/factory/warnings.md (rows from scaffold/01, scaffold/02,
> scaffold/03, scaffold/04). It changes test infrastructure and tool config only, before
> any bot code lands in this feature. The builder rewrites the existing validator-owned
> test files named below because those files are this ticket's deliverable; the validator
> then writes the tests that check the criteria.

## Goal

Replace the hand-written YAML readers in the tests with `pyyaml`, harden the test network
block before provider code exists, and narrow the Ruff exclusion so only Markdown is
skipped.

## Scope

Design references: section 5 (pyyaml and types-PyYAML approved as dev packages, tests
only, never imported by `nba_bot/`), section 6.1 (network block), docs/standards/python.md.

1. **Packages.** Add `pyyaml` and `types-PyYAML` to the `dev` extra in `pyproject.toml`,
   each pinned to an exact version (`==`), like the other dependencies.
2. **YAML tests on pyyaml.** Rewrite these files to read YAML with `yaml.safe_load` and
   assert on the parsed structure:
   - `tests/functional/test_ci_workflow_criteria.py`: remove the hand-written indentation
     parser (`_KEY`, `_scalar`, `_lines`, `_parse`) and the `test_parser_reads_steps_as_list_of_mappings`
     test that only exists to check that parser.
   - `tests/functional/test_ship_workflow_criteria.py`: read `ship.yml` structure (`on`,
     `permissions`, the job `if:`, the step's `env` and `run`) from the parsed mapping
     instead of `_top_block`/regexes over indentation. Remove the unused `_top_level_keys()`
     and the unused first element of each `SETTINGS` tuple. Where a doc test pins a whole
     sentence of `docs/ops/github-settings.md`, change it to check the key terms of that
     statement, so harmless rewording does not break it.
   - `tests/functional/test_telemetry_criteria.py`: read `telemetry/otel-collector.yaml`
     with `yaml.safe_load`; remove `_block` and `_configured_output_path()`, and use one
     helper for the file exporter path in every test that needs it (criteria 5, 6, 7 of
     scaffold/04).
   - `tests/e2e/test_scaffold_feature.py`: where it reads YAML structure (workflow name,
     job id, triggers, collector endpoint), read it from the parsed mapping.
   Each rewritten file reads each YAML file through one module-level path constant, so a
   test can point it at a modified copy. Text searches over the raw file that are not
   structure checks (for example "no `secrets.` reference") may stay as text searches.
   The rewritten tests must keep checking every criterion the old tests checked.
3. **Shared launcher loader.** Move the load-`telemetry/run_claude.py`-by-path helper that
   is copied in `tests/unit/test_run_claude.py` (`_load`) and
   `tests/functional/test_telemetry_criteria.py` (`_launcher`) into one shared fixture or
   helper in `tests/conftest.py`, and use it from both files.
4. **Network block.** In `tests/conftest.py`, extend the autouse `block_network` fixture so
   that `socket.socket.connect_ex`, `socket.socket.sendto`, and `socket.socket.sendmsg` raise
   the same `RuntimeError` as `connect`, before any packet is sent.
5. **Ruff exclusion.** Replace `extend-exclude = ["docs"]` under `[tool.ruff]` with an
   exclusion of Markdown files only (`"*.md"`), placed under `[tool.ruff.format]` (and
   under `[tool.ruff]` only if Ruff also lints Markdown in this version). State in the pull
   request which Ruff behavior made the exclusion necessary.

## Out of scope

- Any file under `nba_bot/` (no product code in this ticket).
- `.github/workflows/*.yml`, `telemetry/otel-collector.yaml`, `telemetry/run_claude.py`,
  and every doc under `docs/ops/` (ticket 02 changes some of them).
- Removing or merging the duplicated criterion 1 and 2 assertions between the unit and
  functional launcher tests (accepted under the who-writes-what split; only the loader
  helper is shared).
- Whether the launcher strips `OTEL_LOG_USER_PROMPTS` / `OTEL_LOG_ASSISTANT_RESPONSES`, and
  launcher handling of `OSError` (both need the architect; see the README).
- Any other package.

## Acceptance criteria

1. Given `pyproject.toml`, when the `dev` extra is read with `tomllib`, then it contains
   exactly one `pyyaml==<version>` entry and exactly one `types-PyYAML==<version>` entry,
   both pinned with `==`, and every other dependency entry is unchanged from `main`.
2. Given a clean virtual environment, when `pip install -e ".[dev]"` runs and then
   `python -c "import yaml"` runs, then both exit 0.
3. Given the repository, when every `.py` file under `nba_bot/` is searched for
   `import yaml` and `from yaml`, then there are no matches.
4. Given `tests/functional/test_ci_workflow_criteria.py`, when it is read, then it calls
   `yaml.safe_load`, and it defines none of `_KEY`, `_scalar`, `_lines`, `_parse`.
5. Given `tests/functional/test_ship_workflow_criteria.py`, when it is read, then it calls
   `yaml.safe_load`, it defines no `_top_level_keys` and no `_top_block`, and each entry of
   `SETTINGS` (if it still exists) has no element that no test reads.
6. Given `tests/functional/test_telemetry_criteria.py`, when it is read, then it calls
   `yaml.safe_load`, it defines no `_block` and no `_configured_output_path`, and exactly
   one function in the file reads the file exporter's `path` from the parsed collector
   config.
7. Given a copy of `ci.yml` with `workflow_dispatch` removed from `on`, when the criterion 1
   tests in `test_ci_workflow_criteria.py` are pointed at the copy (by patching the
   module's path constant), then at least one of them fails; and given the unmodified
   `ci.yml`, then all tests in the file pass.
8. Given a copy of `ship.yml` whose `on.workflow_run.types` is `[requested]` instead of
   `[completed]`, when the criterion 1 test in `test_ship_workflow_criteria.py` is pointed
   at the copy, then it fails; and given the unmodified `ship.yml`, then all tests in the
   file pass.
9. Given a copy of `otel-collector.yaml` whose file exporter `path` is quoted
   (`path: "telemetry/output/claude-code.json"`), when the telemetry criteria 5, 6, and 7
   tests are pointed at the copy, then they all pass; and given a copy whose `path` is
   `/tmp/claude-code.json`, then the criterion 5 test fails.
10. Given `tests/conftest.py`, when it is read, then it defines one shared way to load
    `telemetry/run_claude.py` by path, and neither `tests/unit/test_run_claude.py` nor
    `tests/functional/test_telemetry_criteria.py` contains its own
    `importlib.util.spec_from_file_location` call for that file.
11. Given any test, when it calls `socket.socket(socket.AF_INET, socket.SOCK_STREAM).connect_ex(("127.0.0.1", 9))`,
    then `RuntimeError` is raised (no errno is returned).
12. Given any test, when it calls `socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", ("127.0.0.1", 9))`
    or `.sendmsg([b"x"], [], 0, ("127.0.0.1", 9))` on a UDP socket, then `RuntimeError` is
    raised.
13. Given any test, when it calls `socket.create_connection(("127.0.0.1", 9))`, then
    `RuntimeError` is raised (the existing `connect` block still works).
14. Given `pyproject.toml`, when `[tool.ruff]` is read, then neither `exclude` nor
    `extend-exclude` lists `docs` or `docs/`; and when `[tool.ruff.format]` is read, then
    its `exclude` or `extend-exclude` contains `"*.md"`.
15. Given the repository root, when `ruff check .`, `ruff format --check .`, `mypy`, and
    `pytest --cov=nba_bot --cov-branch --cov-fail-under=80` run, then each exits 0, and the
    `ci` check on this ticket's pull request concludes `success`.

## Dependencies

None. First in the feature.

## Files likely touched

- `pyproject.toml`
- `tests/conftest.py`
- `tests/functional/test_ci_workflow_criteria.py`
- `tests/functional/test_ship_workflow_criteria.py`
- `tests/functional/test_telemetry_criteria.py`
- `tests/unit/test_run_claude.py`
- `tests/e2e/test_scaffold_feature.py`

## Blast radius

The rewritten tests guard the CI gate, the deploy path, and the telemetry rule. A rewrite
that silently checks less (for example a key lookup that defaults to an empty value) would
let a broken `ci.yml` or `ship.yml` through, which is why criteria 7 to 9 check that the
tests still fail on a broken copy. PyYAML (YAML 1.1) reads the bare key `on` as the boolean
`True`, so a naive `workflow["on"]` lookup raises or silently misses the triggers. A network
block that is too wide could break local `git` subprocess tests later (feature 5); it must
patch only methods on `socket.socket`. Narrowing the Ruff exclusion could make `ruff check .`
or `ruff format --check .` start failing on files under `docs/`.

## Effort

Small (non-test change is about 20 lines in `pyproject.toml` and `tests/conftest.py`; the
rest is test code).
