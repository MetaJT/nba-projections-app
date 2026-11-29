import dataclasses
import os
from datetime import timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from nba_bot.config import BaselineConfig, BotConfig, ConfigError, TrackedPlayer, load_config

ROOT = Path(__file__).resolve().parents[2]
BOT_TOML = ROOT / "config" / "bot.toml"

EXPECTED_PLAYERS = [
    (1629029, "Luka Dončić"),
    (1641705, "Victor Wembanyama"),
    (1628369, "Jayson Tatum"),
    (203507, "Giannis Antetokounmpo"),
    (1628983, "Shai Gilgeous-Alexander"),
    (203999, "Nikola Jokić"),
]


def _write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "bot.toml"
    p.write_text(text, encoding="utf-8")
    return p


def _drop_line(text: str, prefix: str) -> str:
    lines = text.splitlines()
    kept = [ln for ln in lines if not ln.startswith(prefix)]
    assert len(kept) < len(lines), prefix
    return "\n".join(kept) + "\n"


def test_committed_config_values() -> None:
    cfg = load_config(BOT_TOML, {})
    assert cfg.league_tz == ZoneInfo("America/New_York")
    assert cfg.display_tz == ZoneInfo("America/New_York")
    assert cfg.season_type == "Regular Season"
    assert cfg.window_min == timedelta(minutes=45)
    assert cfg.window_max == timedelta(minutes=75)
    assert cfg.published_model == "baseline"
    assert cfg.baseline == BaselineConfig(
        version="1.0.0",
        weight_last5=0.5,
        weight_last15=0.3,
        weight_season=0.2,
        back_to_back_minutes_factor=0.96,
        defense_shrink=0.5,
        pace_shrink=1.0,
    )


def test_committed_config_players() -> None:
    cfg = load_config(BOT_TOML, {})
    assert isinstance(cfg.players, tuple)
    assert [(p.id, p.name) for p in cfg.players] == EXPECTED_PLAYERS
    for p in cfg.players:
        assert isinstance(p, TrackedPlayer)
        assert isinstance(p.status_names, tuple)
        assert p.name in p.status_names
    assert cfg.players[0].status_names == ("Luka Doncic", "Luka Dončić")
    assert "Nikola Jokic" in cfg.players[5].status_names


def test_env_defaults() -> None:
    cfg = load_config(BOT_TOML, {})
    assert cfg.db_path == Path("state/nba_bot.sqlite3")
    assert cfg.state_branch == "bot-data"
    assert cfg.discord_webhook_url is None


def test_env_overrides() -> None:
    env = {
        "BOT_DB_PATH": "/tmp/x.sqlite3",
        "BOT_STATE_BRANCH": "other",
        "DISCORD_WEBHOOK_URL": "https://example.invalid/hook",
    }
    cfg = load_config(BOT_TOML, env)
    assert cfg.db_path == Path("/tmp/x.sqlite3")
    assert cfg.state_branch == "other"
    assert cfg.discord_webhook_url == "https://example.invalid/hook"


def test_os_environ_is_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://example.invalid/real")
    assert os.environ["DISCORD_WEBHOOK_URL"]
    assert load_config(BOT_TOML, {}).discord_webhook_url is None


@pytest.mark.parametrize(
    "prefix",
    [
        "league_timezone",
        "display_timezone",
        "season_type",
        "window_min_minutes",
        "window_max_minutes",
        "published",
        "version",
        "window_weights",
        "back_to_back_minutes_factor",
        "defense_shrink",
        "pace_shrink",
    ],
)
def test_missing_top_level_key(tmp_path: Path, prefix: str) -> None:
    text = _drop_line(BOT_TOML.read_text(encoding="utf-8"), prefix)
    with pytest.raises(ConfigError):
        load_config(_write(tmp_path, text), {})


@pytest.mark.parametrize("key", ["id", "name", "status_names"])
def test_missing_player_key(tmp_path: Path, key: str) -> None:
    text = BOT_TOML.read_text(encoding="utf-8")
    lines = text.splitlines()
    idx = next(i for i, ln in enumerate(lines) if ln.startswith(key + " ="))
    del lines[idx]
    with pytest.raises(ConfigError):
        load_config(_write(tmp_path, "\n".join(lines) + "\n"), {})


@pytest.mark.parametrize(
    "weights",
    [
        "{ last5 = 0.5, last15 = 0.3, season = 0.1 }",
        "{ last5 = 0.6, last15 = 0.3, season = 0.2 }",
    ],
)
def test_bad_weights(tmp_path: Path, weights: str) -> None:
    text = BOT_TOML.read_text(encoding="utf-8").replace(
        "{ last5 = 0.5, last15 = 0.3, season = 0.2 }", weights
    )
    with pytest.raises(ConfigError):
        load_config(_write(tmp_path, text), {})


def test_missing_weight_member(tmp_path: Path) -> None:
    text = BOT_TOML.read_text(encoding="utf-8").replace(
        "{ last5 = 0.5, last15 = 0.3, season = 0.2 }", "{ last5 = 0.5, last15 = 0.5 }"
    )
    with pytest.raises(ConfigError):
        load_config(_write(tmp_path, text), {})


@pytest.mark.parametrize(("lo", "hi"), [(75, 75), (80, 75)])
def test_bad_window(tmp_path: Path, lo: int, hi: int) -> None:
    text = (
        BOT_TOML.read_text(encoding="utf-8")
        .replace("window_min_minutes = 45", f"window_min_minutes = {lo}")
        .replace("window_max_minutes = 75", f"window_max_minutes = {hi}")
    )
    with pytest.raises(ConfigError):
        load_config(_write(tmp_path, text), {})


def test_frozen() -> None:
    cfg = load_config(BOT_TOML, {})
    for obj, field in [
        (cfg, "season_type"),
        (cfg.players[0], "name"),
        (cfg.baseline, "version"),
    ]:
        with pytest.raises(dataclasses.FrozenInstanceError):
            setattr(obj, field, "x")
    assert isinstance(cfg, BotConfig)


@pytest.mark.parametrize("value", ["", "  \t\n "])
def test_blank_webhook_is_none(value: str) -> None:
    assert load_config(BOT_TOML, {"DISCORD_WEBHOOK_URL": value}).discord_webhook_url is None


def test_blank_paths_use_defaults() -> None:
    cfg = load_config(BOT_TOML, {"BOT_DB_PATH": "", "BOT_STATE_BRANCH": "   "})
    assert cfg.db_path == Path("state/nba_bot.sqlite3")
    assert cfg.state_branch == "bot-data"


def test_values_are_stripped() -> None:
    env = {
        "BOT_DB_PATH": "  /tmp/x.sqlite3 ",
        "BOT_STATE_BRANCH": " other\n",
        "DISCORD_WEBHOOK_URL": " https://example.invalid/hook ",
    }
    cfg = load_config(BOT_TOML, env)
    assert cfg.db_path == Path("/tmp/x.sqlite3")
    assert cfg.state_branch == "other"
    assert cfg.discord_webhook_url == "https://example.invalid/hook"


@pytest.mark.parametrize("word", ["webhook", "discord.com/api", "token", "secret"])
def test_toml_has_no_credential_words(word: str) -> None:
    assert word not in BOT_TOML.read_text(encoding="utf-8").lower()
