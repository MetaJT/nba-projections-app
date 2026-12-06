# 04: Make the provider tests able to fail and stop the CI skip

**Feature:** test-cleanup
**Status:** merged (PR #33)

> **Cleanup ticket** for docs/standards/testing.md "Every test must be able to fail"
> (approved by Jordan 2026-12-02), cut from these docs/factory/warnings.md rows, which are
> removed from that file now: data-providers/02 `find_packages` test that always skips in
> CI (with its criterion 13 wording), data-providers/02 unit test whose second half never
> compares, data-providers/04 loose `season_type` AST check, and data-providers/05
> early-return test (already replaced in round 2; this ticket confirms the replacement can
> fail).

## Goal

No provider test skips in CI, and every test named below checks exactly what its name says
and is shown to fail when the behavior it checks is broken.

## Scope

Test files only. No file under `nba_bot/`, `config/`, `.github/`, `pyproject.toml` or
`docs/` changes, and no dependency is added.

Ownership (docs/standards/testing.md "Who writes what"):

- **Builder-owned (tests/unit):** `tests/unit/test_provider_protocols.py`. The builder
  changes it and opens the pull request.
- **Validator-owned (tests/functional):**
  `tests/functional/test_provider_protocols_retry_criteria.py`,
  `tests/functional/test_nba_api_schedule_players_criteria.py`,
  `tests/functional/test_espn_status_provider_criteria.py` (fail check only, no edit
  expected). The validator changes these in its step on the same branch.

Fail check: for every criterion below that names a temporary break, the owner makes it, runs
the test and sees it fail, restores the code, and reports the failing output (builder in the
pull request, validator in its report). The break is never committed. If a rewritten test
fails against the unchanged product code, the owner stops and reports it; it goes back to
the TPM.

Builder (tests/unit):

1. `tests/unit/test_provider_protocols.py` `test_pyproject_uses_packages_find`: split into
   two tests named for what they check. One asserts
   `tool.setuptools.packages.find.include == ["nba_bot*"]`. The other reads the `include`
   patterns from `pyproject.toml` and asserts, with `fnmatch` on dotted names (as
   `setuptools.find_packages` does), that every directory under `nba_bot/` with an
   `__init__.py` matches at least one pattern, and that at least three such directories were
   found.

Validator (tests/functional):

2. `test_provider_protocols_retry_criteria.py`: delete
   `test_criterion_13_find_packages_returns_known_packages` (it calls
   `pytest.importorskip("setuptools")`, and setuptools is not installed in `.venv` or CI, so
   it always skips). The `find_packages` half of data-providers/02 criterion 13 is covered
   by the static mirror
   `tests/functional/test_store_reference_criteria.py::test_pyproject_packages_find_covers_every_package_dir`,
   which runs in CI. Criterion 13's wording ("`tool.setuptools` has no `packages` key")
   contradicts `[tool.setuptools.packages.find]`; the reading that holds, and that
   `test_criterion_13_pyproject_uses_packages_find` already checks, is "`tool.setuptools.packages`
   has exactly one key, `find`" (criterion 3 below). The merged data-providers/02 ticket is
   left as written; this ticket records the correction.
3. `test_nba_api_schedule_players_criteria.py` `test_c9b_season_type_config_never_read`:
   assert that no `ast.Attribute` node anywhere in `nba_bot/providers/nba_api_provider.py`
   has `attr == "season_type"` (whatever its owner is called), that the module imports
   neither `nba_bot.config` nor `tomllib`, and that no string constant in it contains
   `bot.toml`; and make the docstring and comments say exactly that.
4. `test_espn_status_provider_criteria.py`
   `test_c13_team_without_injuries_key_is_a_provider_error_and_all_unknown`: no edit expected;
   the validator runs the fail check of criterion 6 and reports it.

## Out of scope

- Adding `setuptools` as a dev dependency (it would also change the dev-dependency lists
  pinned in two validator files, warnings row core/01).
- warnings rows data-providers/02 on `with_retries` re-wrapping `ProviderError` and
  `RetryPolicy` validation, data-providers/03 positional column indexing and the 002
  placeholder coverage, data-providers/04 R20 rule order, and data-providers/05 3xx
  handling and the xfail standard gap. They stay in warnings.md.
- Any product code.

## Acceptance criteria

1. Given `tests/unit/test_provider_protocols.py`, when `pyproject.toml`'s
   `[tool.setuptools.packages.find] include` is temporarily changed to
   `["nba_bot", "nba_bot.storage"]`, then the package-directory test of Scope item 1 fails
   (it reports `nba_bot.providers` as unmatched), and on the unchanged `pyproject.toml` both
   tests of Scope item 1 pass.
2. Given `tests/functional/test_provider_protocols_retry_criteria.py`, when it is searched,
   then `importorskip` and `test_criterion_13_find_packages_returns_known_packages` do not
   appear.
3. Given `test_criterion_13_pyproject_uses_packages_find` (unchanged), when it is read, then
   it asserts `set(tool.setuptools.packages) == {"find"}`; and when the
   `[tool.setuptools.packages.find]` table in `pyproject.toml` is temporarily replaced with
   a `packages = ["nba_bot", "nba_bot.storage", "nba_bot.providers"]` key under a
   `[tool.setuptools]` table, then it fails.
4. Given `test_pyproject_packages_find_covers_every_package_dir`, when `include` is
   temporarily changed to `["nba_bot", "nba_bot.storage"]`, then it fails.
5. Given `test_c9b_season_type_config_never_read`, when the line
   `_UNUSED = lambda settings: settings.season_type` is temporarily added at module level in
   `nba_bot/providers/nba_api_provider.py`, then the test fails; when instead
   `import tomllib` is temporarily added, then it fails; and on the unchanged module it
   passes.
6. Given `test_c13_team_without_injuries_key_is_a_provider_error_and_all_unknown`, when
   `parse_injuries` is temporarily changed to skip a team object that has no `"injuries"`
   key instead of raising, then the test fails.
7. Given a run of the full suite with `pytest -rs`, when the skip summary is read, then no
   test in `tests/functional/test_provider_protocols_retry_criteria.py` is skipped.
8. Given the diff of this ticket's pull request, when the changed files are listed, then
   every changed file is one of the test files named in Scope.
9. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
   `pytest` run, then all pass and coverage stays at or above 80%.

## Dependencies

03 (order only; no file overlap).

## Files likely touched

- Builder: `tests/unit/test_provider_protocols.py`
- Validator: `tests/functional/test_provider_protocols_retry_criteria.py`,
  `tests/functional/test_nba_api_schedule_players_criteria.py`

## Blast radius

Test-only. Removing the skipping test drops nothing that ran in CI. The stricter
`season_type` check fails CI if a later ticket reads any attribute named `season_type` in the
nba_api provider; that is the rule (the season type is passed in, never read from config).

## Effort

Small (test-only; about 50 changed test lines, no product code).
