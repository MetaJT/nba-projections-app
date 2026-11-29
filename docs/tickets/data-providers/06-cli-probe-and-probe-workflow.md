# 06: CLI subcommands begin: `probe`, `main([])` usage rule, `ConfigError` to exit 2, `probe.yml`

**Feature:** data-providers
**Status:** todo (waits for 03 to 05, which are blocked on architect questions)

> Also closes the warnings row scaffold/01 `nba_bot/cli.py` (`main([])` behaviour, decided as
> R9); the row is removed from docs/factory/warnings.md now. The `state` part of R9 (`state`
> with no action) is carried to feature 5, where `state` is built.

## Goal

Turn the CLI into a subcommand parser with its first command, `probe`, which calls every
provider against the real sources and can save the raw responses, plus a
`workflow_dispatch`-only workflow so Jordan can check that stats.nba.com answers GitHub's
runners (design 7.1 risk 1).

## Scope

Design references: sections 4.10 (commands, exit codes, `main([])`, config errors,
`probe`, logging), 3.3 (environment variables, R8), 4.11, 6.2 (fixture file names), 7.1
risk 1, R9, R12.

1. **`nba_bot/cli.py`, parser.** Subparsers; this ticket adds `probe [--save-dir DIR]`.
   `main([])` prints the help text to stderr and returns 2, without loading the config or
   building anything. `--help` and `--version` still print to stdout and return 0. Any other
   usage error returns 2 (argparse). `main` keeps returning an exit code instead of raising
   `SystemExit`.
2. **Config loading.** For a subcommand, `main` reads `BOT_CONFIG_PATH` from `os.environ`
   (unset, empty or whitespace-only means `config/bot.toml`; otherwise the stripped value,
   R8) and calls `load_config(path, os.environ)`. Around that call it catches only
   `ConfigError`, prints one stderr line `config error: <message>`, and returns 2.
3. **`probe` command.** Uses the real `NbaApiStatsProvider` and `EspnStatusProvider` (built
   with their defaults), never opens the store, and needs no state pull. With
   `SystemClock`: `season = season_for(nba_date(now, config.league_tz))`, `today =
   nba_date(now, config.league_tz)`. In this order it fetches and parses:
   `get_season_schedule(season)`, `get_teams()`, `get_players(season)`,
   `get_player_game_logs(season, config.season_type)`,
   `get_team_stats(season, config.season_type)`, and the statuses of `config.players` for
   `today` (via `fetch_injuries` and `parse_injuries`, so an ESPN outage is reported, not
   turned into `UNKNOWN`). It uses the fetch methods and parse functions of tickets 03 to 05
   so each source is called once.
   - For each of the six, one stdout line: `<method>: <n> rows; fields: <f1>, <f2>, ...`,
     where `<method>` is the protocol method name, `<n>` the length of the parsed result,
     and the fields are the dataclass field names of its element type, in order.
   - `--save-dir DIR` writes each raw response as JSON (created with parents if missing):
     `nba_api/schedule_league_v2.json`, `nba_api/common_all_players.json`,
     `nba_api/league_game_log_players.json`, `nba_api/league_dash_team_stats_advanced.json`,
     `nba_api/league_dash_team_stats_opponent_per100.json`, `espn/injuries.json`. Static
     teams are not saved.
   - If a fetch or parse raises, probe prints one stderr line `probe failed: <method>:
     <message>`, goes on with the rest, and returns 1 at the end; otherwise 0.
4. **Logging.** The stdlib `logging` module is configured at INFO to stdout when a
   subcommand runs; the webhook URL is never logged.
5. **`.github/workflows/probe.yml`.** Triggered only by `workflow_dispatch`; `permissions:
   contents: read`; one job on `ubuntu-latest` with `timeout-minutes: 20`; steps: check out
   (same `actions/checkout` version as `ci.yml`), set up Python 3.12 (same
   `actions/setup-python` version as `ci.yml`), `pip install -e .`, then
   `python -m nba_bot probe`. No secrets, no schedule, no other trigger.
6. **`README.md`.** A short "Probe" section: the local command
   `python -m nba_bot probe --save-dir <dir>`, and that `probe.yml` is run by hand from the
   Actions tab once it is on `main` (GitHub runs `workflow_dispatch` only for workflows on
   the default branch).
7. Unit tests with the provider fetch methods monkeypatched to return the saved fixtures.

## Out of scope

- `ingest`, `Deps`, `build_deps`, the `deps` argument of `main`, and the `StoreError` and
  `ProviderError` exit-1 mapping (ticket 07).
- `state`, `pregame`, `eval`, `send` (features 5 and 6), including `state` with no action
  (R9, carried to feature 5).
- Running probe in CI or on a schedule, or uploading its output as an artifact.

## Acceptance criteria

Usage (R9):

1. Given `main([])`, when it runs with `BOT_CONFIG_PATH` set to a path that does not exist,
   then it returns 2, stderr contains `usage:`, stderr does not contain `config error`, and
   stdout is empty.
2. Given `main(["--help"])` and `main(["--version"])`, when each runs, then each returns 0
   and prints to stdout (`usage:` and the package `__version__` respectively).
3. Given `main(["bogus"])` and `main(["probe", "--bogus"])`, when each runs, then each
   returns 2 and prints a usage message to stderr.

Config (R12, R8):

4. Given `BOT_CONFIG_PATH` set to a path that does not exist, when `main(["probe"])` runs,
   then it returns 2, stderr is exactly one line, that line starts with `config error: ` and
   contains the path, stderr has no `Traceback`, and no provider fetch method was called.
5. Given `BOT_CONFIG_PATH` set to a copy of `config/bot.toml` with
   `league_timezone = "America"`, when `main(["probe"])` runs, then it returns 2 and the one
   stderr line starts with `config error: ` (R17 through the CLI).
6. Given the working directory is the repository root and `BOT_CONFIG_PATH` is unset, then
   `""`, then `"   "`, when `main(["probe"])` runs each time with the fetch methods
   monkeypatched to the fixtures, then each returns 0 (the default `config/bot.toml` was
   used); and given `BOT_CONFIG_PATH` set to `"  <tmp copy of bot.toml>  "`, then the copy
   is loaded (a copy with one tracked player gives `get_statuses: 1 rows`).

Probe (fetch methods of `NbaApiStatsProvider` and `EspnStatusProvider` monkeypatched to
return the saved fixtures; `SystemClock.now` patched to `2026-11-28T18:00:00+00:00`):

7. Given the fixtures, when `main(["probe"])` runs, then it returns 0 and stdout holds, in
   order, exactly one line for each of `get_season_schedule`, `get_teams`, `get_players`,
   `get_player_game_logs`, `get_team_stats`, `get_statuses`, each equal to
   `<method>: <n> rows; fields: <names>` where `<n>` is the length of the matching parse
   function's result on that fixture (`get_statuses`: 6) and `<names>` are
   `ScheduledGame`, `Team`, `PlayerInfo`, `PlayerGameLog`, `TeamSeasonStats` and
   `PlayerStatus` field names joined by `, `.
8. Given the patched clock, when `main(["probe"])` runs, then the season fetches received
   `"2026-27"`, the game-log and team-stats fetches received `"Regular Season"` (from
   config), and the statuses were parsed for the config's six players.
9. Given `--save-dir <tmp>/out` where `<tmp>/out` does not exist, when `main(["probe",
   "--save-dir", ...])` runs, then it returns 0 and the six files named in scope item 3
   exist under `<tmp>/out`, each `json.load`s to exactly what its patched fetch returned
   (the advanced and opponent files to the two halves of `fetch_team_stats`), and no other
   file was written.
10. Given `fetch_player_game_logs` patched to raise `ProviderError("down")`, when
    `main(["probe", "--save-dir", d])` runs, then it returns 1, stderr has exactly one line
    `probe failed: get_player_game_logs: down`, stdout still has the five other lines, and
    the five other raw files were written.
11. Given `fetch_injuries` patched to raise `ProviderError("espn down")`, when
    `main(["probe"])` runs, then it returns 1 and stderr has exactly one line
    `probe failed: get_statuses: espn down`.
12. Given `BOT_DB_PATH` set to `<tmp>/missing-dir/db.sqlite3`, when `main(["probe"])` runs
    with the fixtures, then it returns 0 and `<tmp>/missing-dir` does not exist afterwards
    (probe never opens the store).
13. Given `DISCORD_WEBHOOK_URL` set to a sentinel, when `main(["probe"])` runs, then the
    sentinel appears in neither stdout nor stderr.

Workflow and docs:

14. Given `.github/workflows/probe.yml` loaded with `yaml.safe_load`, when it is inspected,
    then its trigger mapping has exactly one key, `workflow_dispatch`; top-level
    `permissions` equals `{"contents": "read"}`; there is exactly one job, with
    `runs-on: ubuntu-latest` and `timeout-minutes: 20`; its steps use the same
    `actions/checkout` and `actions/setup-python` references as `ci.yml`, set
    `python-version` `"3.12"`, run `pip install -e .`, and the last step runs exactly
    `python -m nba_bot probe`; and the file text contains no `secrets.`.
15. Given `README.md`, when it is read, then it has a section containing
    `python -m nba_bot probe --save-dir` and the word `workflow_dispatch` or the phrase
    `Run workflow`.
16. Given `nba_bot/cli.py`, when its imports are scanned, then it imports neither `nba_api`
    nor `requests`.

Gates:

17. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
    `pytest` run, then all pass and coverage stays at or above 80%.

## Dependencies

01 (R17 behind criterion 5), 03, 04 and 05 (the fetch methods and parse functions probe
calls).

## Files likely touched

- `nba_bot/cli.py`
- `.github/workflows/probe.yml`
- `README.md`
- `tests/unit/test_cli.py`, a new `tests/unit/test_cli_probe.py` (no existing test pins
  `main([])` returning 0; the `--help`, `--version` and `--bogus` tests stay valid)

## Blast radius

`cli.main` is the entry point of every workflow from feature 5 on: a parser change that
turns a usage error into exit 0 or 1, or that loads the config for `main([])`, breaks the
exit-code contract of 4.10. A probe that opened the store would fail on the runner (no
`state/` directory) and would hide whether the sources answered. A `probe.yml` with a
schedule or a secret would call the sources unattended or expose a credential in a public
repository.

## Effort

Medium (about 150 lines of code and a 25-line workflow).
