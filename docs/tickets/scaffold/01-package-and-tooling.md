# 01: Python package, tooling config, test harness, and README

**Feature:** scaffold
**Status:** merged (PR #2)

> **Checks for this ticket:** the CI gates do not exist yet (ci.yml arrives in ticket 02, and
> no ruleset requires it until feature 1 merges to `main`). The reviewer and Jordan are the
> only checks on this pull request. The builder and validator run the four gate commands
> locally and paste their output into the pull request.

## Goal

Create an installable `nba_bot` package with all tool configuration and a test harness
that blocks network access, so the four CI gates pass locally on an almost empty project.

## Scope

Design references: section 2.1 (layout), section 5 (packages and tool configuration),
section 6.1 (socket block), section 8 feature 1.

- `pyproject.toml`:
  - build backend setuptools; Python 3.12 (`requires-python` admits 3.12).
  - Runtime dependencies: `nba_api`, `requests`. `dev` extra: `pytest`, `pytest-cov`,
    `ruff`, `mypy`, `types-requests`. Every dependency (runtime, dev, and build) pinned to
    an exact version with `==`.
  - Ruff: line length 100, rule sets `E, F, W, I, B, UP, ANN`.
  - mypy: `strict = true`, `files = ["nba_bot", "tests"]`, `ignore_missing_imports` for
    `nba_api.*` only.
  - pytest: `testpaths = ["tests"]`.
  - coverage: `source = ["nba_bot"]`, `branch = true`, `fail_under = 80`.
  - The package version is defined once and exposed as `nba_bot.__version__`.
- `nba_bot/__init__.py` (with `__version__`), `nba_bot/__main__.py` (calls `cli.main()` and
  exits with its return code), `nba_bot/cli.py` with
  `main(argv: Sequence[str] | None = None) -> int` supporting `--help` and `--version`
  only. `main` returns an exit code instead of letting `SystemExit` escape.
- `tests/conftest.py` with an autouse fixture that patches `socket.socket.connect` so any
  connection attempt raises.
- Empty directories `tests/unit/`, `tests/integration/`, `tests/functional/`, `tests/e2e/`,
  `tests/fixtures/`, each kept with a `.gitkeep` (or an `__init__.py` where the builder's
  test layout needs one).
- Builder unit tests in `tests/unit/`: one for `main(["--version"])`, one for `--help`, one
  proving the socket block raises.
- `.gitignore`: Python build and cache artifacts, virtual environments, coverage output,
  and `state/`.
- `README.md`: a "Local development" section with the commands
  `pip install -e ".[dev]"`, `ruff check .`, `ruff format --check .`, `mypy`, `pytest`.

## Out of scope

- Any bot behavior: config loading, domain types, storage, providers, other CLI commands
  (`state`, `ingest`, `pregame`, `eval`, `send`, `probe`). The `Deps` dataclass and
  `build_deps` from section 4.10 come in later features.
- `.github/workflows/` (tickets 02 and 03).
- `config/bot.toml` (feature 2).
- `.claude/settings.json` and anything telemetry (ticket 04).
- Changes to `docs/standards/`, `docs/design/`, or `CLAUDE.md`.
- Behavior of `main([])` (no arguments) is not specified by this ticket.

## Acceptance criteria

1. Given a fresh clone and a Python 3.12 virtual environment, when
   `pip install -e ".[dev]"` is run, then it exits 0 and `python -c "import nba_bot"`
   exits 0.
2. Given `pyproject.toml`, when its runtime dependencies, `dev` extra, and
   `build-system.requires` are read, then every entry is pinned with `==` to one exact
   version, the runtime list is exactly `nba_api` and `requests`, and the `dev` extra is
   exactly `pytest`, `pytest-cov`, `ruff`, `mypy`, `types-requests`.
3. Given `pyproject.toml`, when the tool sections are read, then ruff has
   `line-length = 100` and selects exactly `E, F, W, I, B, UP, ANN`; mypy has
   `strict = true`, `files = ["nba_bot", "tests"]`, and an override with
   `ignore_missing_imports = true` for module `nba_api.*` and no other module; pytest has
   `testpaths = ["tests"]`; coverage has `source = ["nba_bot"]`, `branch = true`, and
   `fail_under = 80`.
4. Given the installed package, when `main(["--version"])` is called, then it returns 0
   and the captured stdout contains the value of `nba_bot.__version__`.
5. Given the installed package, when `main(["--help"])` is called, then it returns 0 and
   the captured stdout contains `usage:`.
6. Given the installed package, when `main(["--bogus"])` is called, then it returns 2 and
   does not raise `SystemExit` (usage error code, section 4.10).
7. Given the installed package, when `python -m nba_bot --version` is run as a subprocess,
   then it exits 0 and prints `nba_bot.__version__`.
8. Given any test run under `tests/`, when the test calls
   `socket.socket(socket.AF_INET, socket.SOCK_STREAM).connect(("127.0.0.1", 9))`, then an
   exception is raised that is not a `ConnectionRefusedError` or other `OSError` from the
   operating system, showing the connection was blocked before it was attempted.
9. Given the repository root after install, when each of `ruff check .`,
   `ruff format --check .`, `mypy`, and `pytest --cov=nba_bot --cov-branch --cov-fail-under=80`
   is run, then each exits 0.
10. Given `.gitignore`, when `git check-ignore state/nba_bot.sqlite3` is run, then it exits
    0 (the path is ignored).
11. Given `README.md`, when read, then it contains each of the five commands
    `pip install -e ".[dev]"`, `ruff check .`, `ruff format --check .`, `mypy`, and `pytest`.
12. Given the directories `tests/unit/`, `tests/integration/`, `tests/functional/`,
    `tests/e2e/`, and `tests/fixtures/`, when the repository is cloned fresh, then each
    directory exists.

## Dependencies

None.

## Files likely touched

- `pyproject.toml`
- `nba_bot/__init__.py`, `nba_bot/__main__.py`, `nba_bot/cli.py`
- `tests/conftest.py`, `tests/unit/test_cli.py`, `tests/unit/test_network_block.py`
- `tests/{unit,integration,functional,e2e,fixtures}/.gitkeep`
- `.gitignore`
- `README.md`

## Blast radius

Every later ticket builds on this. A wrong tool setting (for example mypy not checking
`tests/`, or coverage not measuring `nba_bot/`) silently weakens every CI gate that comes
after. A socket block that does not actually block lets later tests reach the real NBA API
or Discord without anyone noticing. A `.gitignore` that misses `state/` could let the
database be committed to the public repository.

## Effort

Small.
