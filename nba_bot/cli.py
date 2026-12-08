"""Command-line interface."""

import argparse
import dataclasses
import json
import logging
import os
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nba_bot import __version__
from nba_bot.clock import Clock, SystemClock
from nba_bot.config import BotConfig, ConfigError, load_config
from nba_bot.domain import (
    PlayerGameLog,
    PlayerInfo,
    PlayerPosition,
    PlayerStatus,
    ScheduledGame,
    Team,
    TeamSeasonStats,
)
from nba_bot.jobs.backfill import run_backfill
from nba_bot.jobs.ingest import DEFAULT_MAX_AGE, run_ingest
from nba_bot.jobs.positions import refresh_positions
from nba_bot.ops.state_branch import StatePullError, StatePushError, pull_state, push_state
from nba_bot.providers.base import (
    PositionProvider,
    ProviderError,
    StatsProvider,
    StatusProvider,
)
from nba_bot.providers.espn_status_provider import EspnStatusProvider, parse_injuries
from nba_bot.providers.nba_api_provider import (
    NbaApiStatsProvider,
    _result_set_rows,
    parse_player_game_logs,
    parse_player_positions,
    parse_players,
    parse_position,
    parse_schedule,
    parse_team_stats,
    parse_teams,
)
from nba_bot.seasons import nba_date, previous_seasons, season_for
from nba_bot.storage.base import Store, StoreError
from nba_bot.storage.sqlite_store import SqliteStore

DEFAULT_CONFIG_PATH = "config/bot.toml"


@dataclass
class Deps:
    config: BotConfig
    store: Store
    stats_provider: StatsProvider
    status_provider: StatusProvider
    clock: Clock
    position_provider: PositionProvider | None = None


def build_deps(config: BotConfig) -> Deps:
    """Build the real dependencies. Opens the store; opens no socket."""
    clock = SystemClock()
    stats_provider = NbaApiStatsProvider()
    return Deps(
        config=config,
        store=SqliteStore(config.db_path),
        stats_provider=stats_provider,
        status_provider=EspnStatusProvider(clock),
        clock=clock,
        position_provider=stats_provider,
    )


def _build_parser() -> tuple[argparse.ArgumentParser, argparse.ArgumentParser]:
    parser = argparse.ArgumentParser(prog="nba_bot", description="NBA projection bot.")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command")
    probe = sub.add_parser("probe", help="call every provider against the real sources")
    probe.add_argument(
        "--save-dir", type=Path, default=None, help="write each raw response here as JSON"
    )
    ingest = sub.add_parser("ingest", help="refresh the stored NBA data")
    ingest.add_argument("--force", action="store_true", help="refresh even if data is fresh")
    backfill = sub.add_parser("backfill", help="load past seasons' logs and all positions once")
    backfill.add_argument("--force", action="store_true", help="fetch even if already stored")
    positions = sub.add_parser("positions", help="refresh the current season's positions")
    positions.add_argument("--force", action="store_true", help="refresh even if data is fresh")
    state = sub.add_parser("state", help="pull or push the database on the state branch")
    actions = state.add_subparsers(dest="action")
    actions.add_parser("pull", help="restore the database from the state branch")
    push = actions.add_parser("push", help="save a changed database to the state branch")
    push.add_argument("--message", required=True, help="commit message for the state branch")
    return parser, state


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


def _describe_positions(season: str, raw: dict[str, Any]) -> str:
    """Describe a player-index response, listing every raw POSITION text it holds."""
    parsed = parse_player_positions(raw, season)
    texts = [row["POSITION"] for row in _result_set_rows(raw, "PlayerIndex")]
    counts = Counter(json.dumps(text) for text in texts)
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    listed = ", ".join(f"{text}={count}" for text, count in ordered)
    unparsed = sum(1 for text in texts if parse_position(text or "") == ())
    names = ", ".join(f.name for f in dataclasses.fields(PlayerPosition))
    return (
        f"get_player_positions({season}): {len(parsed)} rows; fields: {names}; "
        f"positions: {listed}; unparsed: {unparsed}"
    )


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
            text = str(exc) if isinstance(exc, ProviderError) else f"{type(exc).__name__}: {exc}"
            one_line = text.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
            print(f"probe failed: {method}: {one_line}", file=sys.stderr)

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

    def positions(position_season: str, name: str) -> str:
        raw = nba.fetch_player_positions(position_season)
        _save(save_dir, name, raw)
        return _describe_positions(position_season, raw)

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
    step(
        f"get_player_positions({season})",
        lambda: positions(season, "nba_api/player_index.json"),
    )
    past = previous_seasons(season, config.backfill_past_seasons)
    if past:
        oldest = past[-1]
        step(
            f"get_player_positions({oldest})",
            lambda: positions(oldest, f"nba_api/player_index_{oldest}.json"),
        )
    step("get_statuses", statuses)
    return 1 if failed else 0


def _run_ingest(deps: Deps, force: bool) -> int:
    summary = run_ingest(
        deps.store,
        deps.stats_provider,
        deps.clock,
        deps.config,
        None if force else DEFAULT_MAX_AGE,
    )
    logging.getLogger("nba_bot.ingest").info(
        "ingest: skipped=%s games=%d players=%d logs=%d team_stats=%d",
        summary.skipped,
        summary.games,
        summary.players,
        summary.logs,
        summary.team_stats,
    )
    return 0


def _run_backfill(deps: Deps, position_provider: PositionProvider, force: bool) -> int:
    summary = run_backfill(
        deps.store, deps.stats_provider, position_provider, deps.clock, deps.config, force
    )
    logging.getLogger("nba_bot.backfill").info(
        "backfill: seasons=%s skipped=%s logs=%d positions=%d players_without_position=%d",
        summary.seasons,
        summary.skipped,
        summary.logs,
        summary.positions,
        summary.players_without_position,
    )
    return 0


def _run_positions(deps: Deps, position_provider: PositionProvider, force: bool) -> int:
    count = refresh_positions(
        deps.store,
        position_provider,
        deps.clock,
        deps.config,
        None if force else DEFAULT_MAX_AGE,
    )
    season = season_for(nba_date(deps.clock.now(), deps.config.league_tz))
    logging.getLogger("nba_bot.positions").info("positions: season=%s items=%d", season, count)
    return 0


def _run_job(deps: Deps, command: str, force: bool) -> int:
    position_provider = deps.position_provider
    if command != "ingest" and position_provider is None:
        print("config error: no position provider", file=sys.stderr)
        return 2
    try:
        if position_provider is not None and command == "backfill":
            return _run_backfill(deps, position_provider, force)
        if position_provider is not None and command == "positions":
            return _run_positions(deps, position_provider, force)
        return _run_ingest(deps, force)
    except StoreError as exc:
        print(f"store error: {exc}", file=sys.stderr)
        return 1
    except ProviderError as exc:
        message = str(exc).replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
        print(f"provider error: {message}", file=sys.stderr)
        return 1


def _run_state(config: BotConfig, action: str, message: str | None) -> int:
    try:
        if action == "pull":
            pull_state(Path.cwd(), config.state_branch, config.db_path)
        else:
            push_state(Path.cwd(), config.state_branch, config.db_path, message or "")
    except (StatePullError, StatePushError) as exc:
        text = str(exc).replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
        print(f"state error: {text}", file=sys.stderr)
        return 1
    return 0


def main(argv: Sequence[str] | None = None, deps: Deps | None = None) -> int:
    """Run the CLI and return an exit code instead of raising SystemExit."""
    parser, state_parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        return code if isinstance(code, int) else 1
    if args.command is None:
        parser.print_help(sys.stderr)
        return 2
    if args.command == "state" and args.action is None:
        state_parser.print_help(sys.stderr)
        return 2
    logging.basicConfig(level=logging.INFO, stream=sys.stdout)
    if deps is not None:
        if args.command == "state":
            return _run_state(deps.config, args.action, getattr(args, "message", None))
        if args.command in ("ingest", "backfill", "positions"):
            return _run_job(deps, args.command, args.force)
        return _run_probe(deps.config, args.save_dir)
    try:
        config = load_config(_config_path(), os.environ)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    if args.command == "state":
        return _run_state(config, args.action, getattr(args, "message", None))
    if args.command == "probe":
        return _run_probe(config, args.save_dir)
    try:
        built = build_deps(config)
    except StoreError as exc:
        print(f"store error: {exc}", file=sys.stderr)
        return 1
    try:
        return _run_job(built, args.command, args.force)
    finally:
        close = getattr(built.store, "close", None)
        if callable(close):
            close()
