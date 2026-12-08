"""Typed bot configuration loaded from config/bot.toml and an environment mapping."""

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_DB_PATH = "state/nba_bot.sqlite3"
DEFAULT_STATE_BRANCH = "bot-data"
_WEIGHT_TOLERANCE = 1e-9
_MAX_PAST_SEASONS = 3


class ConfigError(Exception):
    """Raised when the config file is missing a key or has inconsistent values."""


@dataclass(frozen=True)
class TrackedPlayer:
    id: int
    name: str
    status_names: tuple[str, ...]


@dataclass(frozen=True)
class BaselineConfig:
    version: str
    weight_last5: float
    weight_last15: float
    weight_season: float
    back_to_back_minutes_factor: float
    defense_shrink: float
    pace_shrink: float


@dataclass(frozen=True)
class BotConfig:
    players: tuple[TrackedPlayer, ...]
    league_tz: ZoneInfo
    display_tz: ZoneInfo
    season_type: str
    window_min: timedelta
    window_max: timedelta
    published_model: str
    baseline: BaselineConfig
    db_path: Path
    state_branch: str
    discord_webhook_url: str | None = field(repr=False)
    backfill_past_seasons: int = 3


def _env_value(env: Mapping[str, str], key: str) -> str | None:
    """Return the stripped value, or None when unset, empty, or whitespace-only."""
    value = env.get(key)
    if value is None:
        return None
    value = value.strip()
    return value or None


def _get(table: Mapping[str, Any], key: str, where: str) -> Any:  # noqa: ANN401
    try:
        return table[key]
    except KeyError:
        raise ConfigError(f"missing config key: {where}{key}") from None


def _parse_player(raw: Mapping[str, Any]) -> TrackedPlayer:
    return TrackedPlayer(
        id=_get(raw, "id", "players."),
        name=_get(raw, "name", "players."),
        status_names=tuple(_get(raw, "status_names", "players.")),
    )


def _zone(raw: Mapping[str, Any], key: str, path: Path) -> ZoneInfo:
    name = _get(raw, key, "")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise ConfigError(f"{path}: unknown time zone in {key}: {name!r}") from exc


def load_config(path: Path, env: Mapping[str, str]) -> BotConfig:
    """Load the config file at `path`; read environment settings only from `env`."""
    try:
        with path.open("rb") as f:
            raw = tomllib.load(f)
    except OSError as exc:
        raise ConfigError(f"{path}: cannot read file: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: invalid TOML: {exc}") from exc

    posting = _get(raw, "posting", "")
    window_min = timedelta(minutes=_get(posting, "window_min_minutes", "posting."))
    window_max = timedelta(minutes=_get(posting, "window_max_minutes", "posting."))
    if window_min >= window_max:
        raise ConfigError("posting.window_min_minutes must be less than window_max_minutes")

    model = _get(raw, "model", "")
    published_model = _get(model, "published", "model.")

    backfill = _get(raw, "backfill", "")
    past_seasons = _get(backfill, "past_seasons", "backfill.")
    if (
        not isinstance(past_seasons, int)
        or isinstance(past_seasons, bool)
        or not 0 <= past_seasons <= _MAX_PAST_SEASONS
    ):
        raise ConfigError(
            f"backfill.past_seasons must be an integer from 0 to {_MAX_PAST_SEASONS}: "
            f"{past_seasons!r}"
        )

    base = _get(raw, "baseline", "")
    weights = _get(base, "window_weights", "baseline.")
    last5 = _get(weights, "last5", "baseline.window_weights.")
    last15 = _get(weights, "last15", "baseline.window_weights.")
    season = _get(weights, "season", "baseline.window_weights.")
    if abs(last5 + last15 + season - 1.0) > _WEIGHT_TOLERANCE:
        raise ConfigError("baseline.window_weights must sum to 1.0")
    baseline = BaselineConfig(
        version=_get(base, "version", "baseline."),
        weight_last5=last5,
        weight_last15=last15,
        weight_season=season,
        back_to_back_minutes_factor=_get(base, "back_to_back_minutes_factor", "baseline."),
        defense_shrink=_get(base, "defense_shrink", "baseline."),
        pace_shrink=_get(base, "pace_shrink", "baseline."),
    )

    raw_players = _get(raw, "players", "")
    if not raw_players:
        raise ConfigError("config has no tracked players")
    players = tuple(_parse_player(p) for p in raw_players)
    league_tz = _zone(raw, "league_timezone", path)
    display_tz = _zone(raw, "display_timezone", path)

    return BotConfig(
        players=players,
        league_tz=league_tz,
        display_tz=display_tz,
        season_type=_get(raw, "season_type", ""),
        window_min=window_min,
        window_max=window_max,
        published_model=published_model,
        baseline=baseline,
        db_path=Path(_env_value(env, "BOT_DB_PATH") or DEFAULT_DB_PATH),
        state_branch=_env_value(env, "BOT_STATE_BRANCH") or DEFAULT_STATE_BRANCH,
        discord_webhook_url=_env_value(env, "DISCORD_WEBHOOK_URL"),
        backfill_past_seasons=past_seasons,
    )
