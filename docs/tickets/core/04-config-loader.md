# 04: Config loader and `config/bot.toml`

**Feature:** core
**Status:** merged (PR #12)

## Goal

Load the tracked players, posting window, model choice, baseline weights, and environment
settings into one typed `BotConfig`, from a committed `config/bot.toml` and the process
environment.

## Scope

Design references: section 3.3 (config file and environment variables), section 4.11
(config types and `load_config`), section 3.1 (the webhook URL is never in the repo),
decisions D4 (45 to 75 minute window), D6 (Eastern display), D9 (regular season only).

- `config/bot.toml` exactly as section 3.3, with one `[[players]]` table for each of the
  six tracked players:

  | id | name |
  | --- | --- |
  | 1629029 | Luka Dončić |
  | 1641705 | Victor Wembanyama |
  | 1628369 | Jayson Tatum |
  | 203507 | Giannis Antetokounmpo |
  | 1628983 | Shai Gilgeous-Alexander |
  | 203999 | Nikola Jokić |

  Luka Dončić's `status_names` is `["Luka Doncic", "Luka Dončić"]` as in section 3.3. Every
  other player's `status_names` contains at least the `name`; for a name with diacritics
  it also contains the plain ASCII spelling (`Nikola Jokic`). No team is configured for
  any player.
- `nba_bot/config.py`: `TrackedPlayer`, `BaselineConfig`, `BotConfig` (frozen, fields as in
  section 4.11), `ConfigError`, and `load_config(path, env)`.
  - `league_tz` and `display_tz` are `ZoneInfo` objects from `league_timezone` and
    `display_timezone`.
  - `window_min` and `window_max` are `timedelta(minutes=...)` from `[posting]`.
  - `baseline` comes from `[baseline]`, with `window_weights.last5`, `.last15`, `.season`
    mapped to `weight_last5`, `weight_last15`, `weight_season`.
  - From `env`: `db_path` from `BOT_DB_PATH` (default `state/nba_bot.sqlite3`),
    `state_branch` from `BOT_STATE_BRANCH` (default `bot-data`), `discord_webhook_url` from
    `DISCORD_WEBHOOK_URL` (default `None`). `load_config` reads only the `env` mapping it is
    given, never `os.environ` directly.
  - Empty and whitespace-only values (section 3.3, decision R8): for each of the three
    variables above, a value that is empty or only whitespace counts as unset, so the
    default applies (`None` for `DISCORD_WEBHOOK_URL`). Any other value is used with
    surrounding whitespace stripped.
  - `ConfigError` on a missing key, window weights that do not sum to 1.0, or
    `window_min >= window_max`.
- Unit tests for `load_config`.

## Out of scope

- Reading `BOT_CONFIG_PATH` (the CLI picks the path in a later feature; `load_config`
  receives it).
- Checking the player ids against nba_api data (feature 3, against the saved fixture).
- Any CLI command, and any use of the config by other modules.
- The `send` command's exit code 2 when `discord_webhook_url` is `None` and `--dry-run` is
  not given (section 4.10, decision R8). `send` does not exist yet; that exit code is a
  criterion of the feature 5 ticket that adds `send`. This ticket delivers the `None` it
  depends on.
- Validation the design does not list (for example unknown time zone names, negative
  minutes, or type checks on values).

## Acceptance criteria

1. Given the committed `config/bot.toml` and `env = {}`, when `load_config` runs, then
   `league_tz == ZoneInfo("America/New_York")`, `display_tz == ZoneInfo("America/New_York")`,
   `season_type == "Regular Season"`, `window_min == timedelta(minutes=45)`,
   `window_max == timedelta(minutes=75)`, and `published_model == "baseline"`.
2. Given the committed `config/bot.toml`, when `load_config` runs, then `baseline` equals
   `BaselineConfig(version="1.0.0", weight_last5=0.5, weight_last15=0.3, weight_season=0.2,
   back_to_back_minutes_factor=0.96, defense_shrink=0.5, pace_shrink=1.0)`.
3. Given the committed `config/bot.toml`, when `load_config` runs, then `players` is a tuple
   of six `TrackedPlayer` whose `(id, name)` pairs are exactly the six in the Scope table,
   in that order; each `status_names` is a non-empty tuple containing its `name`; Luka
   Dončić's is `("Luka Doncic", "Luka Dončić")`; and Nikola Jokić's contains
   `"Nikola Jokic"`.
4. Given `env = {}`, when `load_config` runs, then `db_path == Path("state/nba_bot.sqlite3")`,
   `state_branch == "bot-data"`, and `discord_webhook_url is None`.
5. Given `env = {"BOT_DB_PATH": "/tmp/x.sqlite3", "BOT_STATE_BRANCH": "other",
   "DISCORD_WEBHOOK_URL": "https://example.invalid/hook"}`, when `load_config` runs, then
   `db_path == Path("/tmp/x.sqlite3")`, `state_branch == "other"`, and
   `discord_webhook_url == "https://example.invalid/hook"`.
6. Given `DISCORD_WEBHOOK_URL` set in `os.environ` (via `monkeypatch`) and `env = {}`, when
   `load_config` runs, then `discord_webhook_url is None`.
7. Given a copy of `bot.toml` with any one of these keys removed: `league_timezone`,
   `display_timezone`, `season_type`, `posting.window_min_minutes`,
   `posting.window_max_minutes`, `model.published`, `baseline.version`,
   `baseline.window_weights`, `baseline.back_to_back_minutes_factor`,
   `baseline.defense_shrink`, `baseline.pace_shrink`, or a player's `id`, `name`, or
   `status_names`, when `load_config` runs, then `ConfigError` is raised (one test case per
   key).
8. Given a copy of `bot.toml` with `window_weights = { last5 = 0.5, last15 = 0.3, season = 0.1 }`,
   when `load_config` runs, then `ConfigError` is raised; and with
   `{ last5 = 0.6, last15 = 0.3, season = 0.2 }`, `ConfigError` is raised.
9. Given a copy of `bot.toml` with `window_min_minutes = 75` and `window_max_minutes = 75`,
   when `load_config` runs, then `ConfigError` is raised; and with `80` and `75`,
   `ConfigError` is raised.
10. Given `BotConfig`, `TrackedPlayer`, and `BaselineConfig` instances, when a field is
    assigned, then `dataclasses.FrozenInstanceError` is raised.
11. Given `env = {"DISCORD_WEBHOOK_URL": ""}`, and separately
    `env = {"DISCORD_WEBHOOK_URL": "  \t\n "}`, when `load_config` runs, then
    `discord_webhook_url is None` in both cases (decision R8).
12. Given `env = {"BOT_DB_PATH": "", "BOT_STATE_BRANCH": "   "}`, when `load_config` runs,
    then `db_path == Path("state/nba_bot.sqlite3")` and `state_branch == "bot-data"` (the
    defaults).
13. Given `env = {"BOT_DB_PATH": "  /tmp/x.sqlite3 ", "BOT_STATE_BRANCH": " other\n",
    "DISCORD_WEBHOOK_URL": " https://example.invalid/hook "}`, when `load_config` runs, then
    `db_path == Path("/tmp/x.sqlite3")`, `state_branch == "other"`, and
    `discord_webhook_url == "https://example.invalid/hook"` (surrounding whitespace
    stripped).
14. Given `config/bot.toml`, when it is searched (case-insensitive) for `webhook`,
    `discord.com/api`, `token`, and `secret`, then there are no matches.
15. Given the repository root, when the four CI gates run, then all pass and coverage stays
    at or above 80%.

## Dependencies

03 (build order; `config.py` does not import `domain.py`).

## Files likely touched

- `config/bot.toml`
- `nba_bot/config.py`
- `tests/unit/test_config.py`

## Blast radius

Every job and the CLI read `BotConfig`. A wrong window turns into missed or early pre-game
posts. Wrong weights change every projection and must bump `baseline.version`. A wrong
`status_names` makes the status provider (feature 3) miss an injury, so an out player could
get a projection. Reading `os.environ` directly would make tests depend on the machine and
could leak a real webhook URL into a test run.

## Effort

Small.
