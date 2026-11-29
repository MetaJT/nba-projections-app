"""Command-line interface."""

import argparse
import dataclasses
import json
import logging
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from nba_bot import __version__
from nba_bot.clock import SystemClock
from nba_bot.config import BotConfig, ConfigError, load_config
from nba_bot.domain import (
    PlayerGameLog,
    PlayerInfo,
    PlayerStatus,
    ScheduledGame,
    Team,
    TeamSeasonStats,
)
from nba_bot.providers.espn_status_provider import EspnStatusProvider, parse_injuries
from nba_bot.providers.nba_api_provider import (
    NbaApiStatsProvider,
    parse_player_game_logs,
    parse_players,
    parse_schedule,
    parse_team_stats,
    parse_teams,
)
from nba_bot.seasons import nba_date, season_for

DEFAULT_CONFIG_PATH = "config/bot.toml"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="nba_bot", description="NBA projection bot.")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command")
    probe = sub.add_parser("probe", help="call every provider against the real sources")
    probe.add_argument(
        "--save-dir", type=Path, default=None, help="write each raw response here as JSON"
    )
    return parser


def _config_path() -> Path:
    value = os.environ.get("BOT_CONFIG_PATH", "").strip()
    return Path(value or DEFAULT_CONFIG_PATH)


def _save(save_dir: Path | None, name: str, raw: object) -> None:
    if save_dir is None:
        return
    target = save_dir / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(raw), encoding="utf-8")


def _describe(method: str, rows: Sequence[object], element: type) -> str:
    names = ", ".join(f.name for f in dataclasses.fields(element))
    return f"{method}: {len(rows)} rows; fields: {names}"


def _run_probe(config: BotConfig, save_dir: Path | None) -> int:
    clock = SystemClock()
    now = clock.now()
    today = nba_date(now, config.league_tz)
    season = season_for(today)
    season_type = config.season_type
    nba = NbaApiStatsProvider()
    espn = EspnStatusProvider(clock)
    failed = False

    def step(method: str, run: Callable[[], str]) -> None:
        nonlocal failed
        try:
            print(run())
        except Exception as exc:  # report any failure, then go on with the rest
            failed = True
            print(f"probe failed: {method}: {exc}", file=sys.stderr)

    def schedule() -> str:
        raw = nba.fetch_schedule(season)
        _save(save_dir, "nba_api/schedule_league_v2.json", raw)
        return _describe("get_season_schedule", parse_schedule(raw, season), ScheduledGame)

    teams_cache: list[Team] = []

    def teams() -> str:
        teams_cache.extend(parse_teams(nba.fetch_teams()))
        return _describe("get_teams", teams_cache, Team)

    def players() -> str:
        raw = nba.fetch_players(season)
        _save(save_dir, "nba_api/common_all_players.json", raw)
        return _describe("get_players", parse_players(raw), PlayerInfo)

    def game_logs() -> str:
        raw = nba.fetch_player_game_logs(season, season_type)
        _save(save_dir, "nba_api/league_game_log_players.json", raw)
        by_abbr = {t.abbr: t.team_id for t in parse_teams(nba.fetch_teams())}
        parsed = parse_player_game_logs(raw, season, by_abbr)
        return _describe("get_player_game_logs", parsed, PlayerGameLog)

    def team_stats() -> str:
        advanced, opponent = nba.fetch_team_stats(season, season_type)
        _save(save_dir, "nba_api/league_dash_team_stats_advanced.json", advanced)
        _save(save_dir, "nba_api/league_dash_team_stats_opponent_per100.json", opponent)
        parsed = parse_team_stats(advanced, opponent, season)
        return _describe("get_team_stats", parsed, TeamSeasonStats)

    def statuses() -> str:
        raw = espn.fetch_injuries()
        _save(save_dir, "espn/injuries.json", raw)
        parsed = parse_injuries(raw, config.players, clock.now())
        return _describe("get_statuses", list(parsed.values()), PlayerStatus)

    step("get_season_schedule", schedule)
    step("get_teams", teams)
    step("get_players", players)
    step("get_player_game_logs", game_logs)
    step("get_team_stats", team_stats)
    step("get_statuses", statuses)
    return 1 if failed else 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return an exit code instead of raising SystemExit."""
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        return code if isinstance(code, int) else 1
    if args.command is None:
        parser.print_help(sys.stderr)
        return 2
    logging.basicConfig(level=logging.INFO, stream=sys.stdout)
    try:
        config = load_config(_config_path(), os.environ)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    return _run_probe(config, args.save_dir)
