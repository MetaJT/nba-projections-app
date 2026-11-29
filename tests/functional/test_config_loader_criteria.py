"""Validator tests for ticket core/04 (config loader and config/bot.toml).

Each test names the acceptance criterion it checks. The real config/bot.toml is loaded as
shipped; variants are written under tmp_path.
"""

from __future__ import annotations

import dataclasses
import os
import re
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from nba_bot.config import (
    BaselineConfig,
    BotConfig,
    ConfigError,
    TrackedPlayer,
    load_config,
)

ROOT = Path(__file__).resolve().parents[2]
BOT_TOML = ROOT / "config" / "bot.toml"

SIX = [
    (1629029, "Luka Dončić"),
    (1641705, "Victor Wembanyama"),
    (1628369, "Jayson Tatum"),
    (203507, "Giannis Antetokounmpo"),
    (1628983, "Shai Gilgeous-Alexander"),
    (203999, "Nikola Jokić"),
]


def _variant(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "bot.toml"
    p.write_text(text, encoding="utf-8")
    return p


def _drop_line(text: str, key: str, occurrence: int = 0) -> str:
    """Remove the Nth line whose first token is `key`."""
    lines = text.splitlines(keepends=True)
    seen = 0
    for i, line in enumerate(lines):
        if re.match(rf"\s*{re.escape(key)}\s*=", line):
            if seen == occurrence:
                del lines[i]
                return "".join(lines)
            seen += 1
    raise AssertionError(f"key {key} not found in bot.toml")


def _real() -> BotConfig:
    return load_config(BOT_TOML, {})


def test_criterion_1_shipped_config_top_level_values() -> None:
    cfg = _real()
    assert cfg.league_tz == ZoneInfo("America/New_York")
    assert cfg.display_tz == ZoneInfo("America/New_York")
    assert cfg.season_type == "Regular Season"
    assert cfg.window_min == timedelta(minutes=45)
    assert cfg.window_max == timedelta(minutes=75)
    assert cfg.published_model == "baseline"


def test_criterion_2_shipped_config_baseline() -> None:
    assert _real().baseline == BaselineConfig(
        version="1.0.0",
        weight_last5=0.5,
        weight_last15=0.3,
        weight_season=0.2,
        back_to_back_minutes_factor=0.96,
        defense_shrink=0.5,
        pace_shrink=1.0,
    )


def test_criterion_3_shipped_config_players() -> None:
    players = _real().players
    assert isinstance(players, tuple)
    assert all(isinstance(p, TrackedPlayer) for p in players)
    assert [(p.id, p.name) for p in players] == SIX
    for p in players:
        assert isinstance(p.status_names, tuple)
        assert p.status_names
        assert p.name in p.status_names
    assert players[0].status_names == ("Luka Doncic", "Luka Dončić")
    assert "Nikola Jokic" in players[5].status_names


def test_criterion_4_defaults_with_empty_env() -> None:
    cfg = _real()
    assert cfg.db_path == Path("state/nba_bot.sqlite3")
    assert cfg.state_branch == "bot-data"
    assert cfg.discord_webhook_url is None


def test_criterion_5_env_values_used() -> None:
    cfg = load_config(
        BOT_TOML,
        {
            "BOT_DB_PATH": "/tmp/x.sqlite3",
            "BOT_STATE_BRANCH": "other",
            "DISCORD_WEBHOOK_URL": "https://example.invalid/hook",
        },
    )
    assert cfg.db_path == Path("/tmp/x.sqlite3")
    assert cfg.state_branch == "other"
    assert cfg.discord_webhook_url == "https://example.invalid/hook"


def test_criterion_6_os_environ_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://example.invalid/from-os")
    monkeypatch.setenv("BOT_DB_PATH", "/os/db.sqlite3")
    monkeypatch.setenv("BOT_STATE_BRANCH", "os-branch")
    cfg = load_config(BOT_TOML, {})
    assert cfg.discord_webhook_url is None
    assert cfg.db_path == Path("state/nba_bot.sqlite3")
    assert cfg.state_branch == "bot-data"
    # A passed mapping wins over a conflicting os.environ.
    cfg2 = load_config(BOT_TOML, {"BOT_STATE_BRANCH": "mine"})
    assert cfg2.state_branch == "mine"


def test_criterion_6_os_environ_not_even_read(monkeypatch: pytest.MonkeyPatch) -> None:
    class Tripwire(dict[str, str]):
        def __getitem__(self, key: str) -> str:
            raise AssertionError("os.environ was read")

        def get(self, *args: object, **kwargs: object) -> str:
            raise AssertionError("os.environ was read")

        def __contains__(self, key: object) -> bool:
            raise AssertionError("os.environ was read")

    with monkeypatch.context() as m:
        m.setattr(os, "environ", Tripwire())
        cfg = load_config(BOT_TOML, {})
    assert cfg.discord_webhook_url is None


REMOVABLE = [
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
    "id",
    "name",
    "status_names",
]


@pytest.mark.parametrize("key", REMOVABLE)
def test_criterion_7_missing_key_raises_config_error(tmp_path: Path, key: str) -> None:
    text = _drop_line(BOT_TOML.read_text(encoding="utf-8"), key)
    with pytest.raises(ConfigError):
        load_config(_variant(tmp_path, text), {})


@pytest.mark.parametrize("key", ["id", "name", "status_names"])
def test_criterion_7_missing_key_in_last_player_raises(tmp_path: Path, key: str) -> None:
    text = _drop_line(BOT_TOML.read_text(encoding="utf-8"), key, occurrence=5)
    with pytest.raises(ConfigError):
        load_config(_variant(tmp_path, text), {})


def test_criterion_7_error_message_names_missing_key(tmp_path: Path) -> None:
    text = _drop_line(BOT_TOML.read_text(encoding="utf-8"), "defense_shrink")
    with pytest.raises(ConfigError, match="defense_shrink"):
        load_config(_variant(tmp_path, text), {})


@pytest.mark.parametrize(
    "weights",
    [
        "{ last5 = 0.5, last15 = 0.3, season = 0.1 }",
        "{ last5 = 0.6, last15 = 0.3, season = 0.2 }",
    ],
)
def test_criterion_8_weights_not_summing_to_one(tmp_path: Path, weights: str) -> None:
    text = BOT_TOML.read_text(encoding="utf-8").replace(
        "{ last5 = 0.5, last15 = 0.3, season = 0.2 }", weights
    )
    assert weights in text
    with pytest.raises(ConfigError):
        load_config(_variant(tmp_path, text), {})


@pytest.mark.parametrize(("lo", "hi"), [(75, 75), (80, 75)])
def test_criterion_9_window_min_not_below_max(tmp_path: Path, lo: int, hi: int) -> None:
    text = (
        BOT_TOML.read_text(encoding="utf-8")
        .replace("window_min_minutes = 45", f"window_min_minutes = {lo}")
        .replace("window_max_minutes = 75", f"window_max_minutes = {hi}")
    )
    with pytest.raises(ConfigError):
        load_config(_variant(tmp_path, text), {})


def test_criterion_10_frozen_dataclasses() -> None:
    cfg = _real()
    for obj, field in [
        (cfg, "state_branch"),
        (cfg.players[0], "name"),
        (cfg.baseline, "version"),
    ]:
        with pytest.raises(dataclasses.FrozenInstanceError):
            setattr(obj, field, "x")


@pytest.mark.parametrize("value", ["", "  \t\n "])
def test_criterion_11_blank_webhook_is_none(value: str) -> None:
    assert load_config(BOT_TOML, {"DISCORD_WEBHOOK_URL": value}).discord_webhook_url is None


def test_criterion_12_blank_db_and_branch_use_defaults() -> None:
    cfg = load_config(BOT_TOML, {"BOT_DB_PATH": "", "BOT_STATE_BRANCH": "   "})
    assert cfg.db_path == Path("state/nba_bot.sqlite3")
    assert cfg.state_branch == "bot-data"


def test_criterion_13_surrounding_whitespace_stripped() -> None:
    cfg = load_config(
        BOT_TOML,
        {
            "BOT_DB_PATH": "  /tmp/x.sqlite3 ",
            "BOT_STATE_BRANCH": " other\n",
            "DISCORD_WEBHOOK_URL": " https://example.invalid/hook ",
        },
    )
    assert cfg.db_path == Path("/tmp/x.sqlite3")
    assert cfg.state_branch == "other"
    assert cfg.discord_webhook_url == "https://example.invalid/hook"


@pytest.mark.parametrize("term", ["webhook", "discord.com/api", "token", "secret"])
def test_criterion_14_no_secret_terms_in_bot_toml(term: str) -> None:
    assert term not in BOT_TOML.read_text(encoding="utf-8").lower()


def test_criterion_14_no_webhook_url_anywhere_in_tracked_files() -> None:
    out = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.split()
    pattern = re.compile(r"discord(app)?\.com/api/webhooks/\d+/\S+")
    for rel in out:
        p = ROOT / rel
        if not p.is_file():
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        assert not pattern.search(text), f"webhook URL found in {rel}"


def test_criterion_15_ci_gates_pass() -> None:
    for cmd in (
        ["ruff", "check", "."],
        ["ruff", "format", "--check", "."],
        ["mypy"],
    ):
        r = subprocess.run([sys.executable, "-m", *cmd], cwd=ROOT, capture_output=True, text=True)
        assert r.returncode == 0, f"{cmd}: {r.stdout}{r.stderr}"


# Not an acceptance criterion: the ticket does not say malformed or missing files raise
# ConfigError (it excludes validation the design does not list). These tests only pin that
# loading fails loudly and the error points at the problem, never returning a config.
def test_malformed_toml_fails_loudly(tmp_path: Path) -> None:
    with pytest.raises(Exception, match="line 1"):
        load_config(_variant(tmp_path, "league_timezone = [unclosed\n"), {})


def test_missing_file_fails_loudly(tmp_path: Path) -> None:
    missing = tmp_path / "nope.toml"
    with pytest.raises(ConfigError, match="nope.toml") as info:
        load_config(missing, {})
    assert str(missing) in str(info.value)
    assert isinstance(info.value.__cause__, FileNotFoundError)
