import dataclasses
import os
import tomllib
from datetime import timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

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


# --- core/12: ConfigError wrapping, hidden webhook, players ---


def _copy_with(tmp_path: Path, old: str, new: str) -> Path:
    text = BOT_TOML.read_text(encoding="utf-8")
    assert old in text
    return _write(tmp_path, text.replace(old, new, 1))


def test_missing_file_is_config_error(tmp_path: Path) -> None:
    path = tmp_path / "nope.toml"
    with pytest.raises(ConfigError) as ei:
        load_config(path, {})
    assert str(path) in str(ei.value)
    assert isinstance(ei.value.__cause__, FileNotFoundError)


def test_directory_is_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError) as ei:
        load_config(tmp_path, {})
    assert str(tmp_path) in str(ei.value)
    assert isinstance(ei.value.__cause__, OSError)


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")
def test_unreadable_file_is_config_error(tmp_path: Path) -> None:
    path = _write(tmp_path, BOT_TOML.read_text(encoding="utf-8"))
    path.chmod(0)
    try:
        with pytest.raises(ConfigError) as ei:
            load_config(path, {})
    finally:
        path.chmod(0o600)
    assert str(path) in str(ei.value)
    assert isinstance(ei.value.__cause__, PermissionError)


def test_invalid_toml_is_config_error(tmp_path: Path) -> None:
    path = _write(tmp_path, "league_timezone = ")
    with pytest.raises(ConfigError) as ei:
        load_config(path, {})
    assert str(path) in str(ei.value)
    assert isinstance(ei.value.__cause__, tomllib.TOMLDecodeError)


@pytest.mark.parametrize("key", ["league_timezone", "display_timezone"])
def test_unknown_zone_is_config_error(tmp_path: Path, key: str) -> None:
    path = _copy_with(tmp_path, f'{key} = "America/New_York"', f'{key} = "America/Nowhere"')
    with pytest.raises(ConfigError) as ei:
        load_config(path, {})
    msg = str(ei.value)
    assert str(path) in msg and key in msg and "America/Nowhere" in msg
    assert isinstance(ei.value.__cause__, ZoneInfoNotFoundError)


@pytest.mark.parametrize(
    ("key", "value"), [("league_timezone", ""), ("display_timezone", "../etc")]
)
def test_invalid_zone_value_is_config_error(tmp_path: Path, key: str, value: str) -> None:
    path = _copy_with(tmp_path, f'{key} = "America/New_York"', f'{key} = "{value}"')
    with pytest.raises(ConfigError) as ei:
        load_config(path, {})
    assert str(path) in str(ei.value) and key in str(ei.value)
    assert isinstance(ei.value.__cause__, ValueError)


def test_webhook_hidden_from_repr() -> None:
    url = "https://example.invalid/hooks/SENTINEL-xyz"
    cfg = load_config(BOT_TOML, {"DISCORD_WEBHOOK_URL": url})
    assert cfg.discord_webhook_url == url
    for text in (repr(cfg), str(cfg)):
        assert "SENTINEL-xyz" not in text
        assert "discord_webhook_url" not in text
    for f in dataclasses.fields(BotConfig):
        assert f.repr is (f.name != "discord_webhook_url")


def test_config_errors_do_not_leak_env(tmp_path: Path) -> None:
    env = {
        "DISCORD_WEBHOOK_URL": "SENT-hook",
        "BOT_DB_PATH": "SENT-db",
        "BOT_CONFIG_PATH": "SENT-cfg",
        "BOT_STATE_BRANCH": "SENT-branch",
    }
    cases = [
        ("America/Nowhere", '"America/New_York"', '"America/Nowhere"'),
        ("nomodel", "[model]", "[nomodel]"),
        ("weights", "last5 = 0.5", "last5 = 0.4"),
        ("window", "window_min_minutes = 45", "window_min_minutes = 90"),
    ]
    paths = [tmp_path / "nope.toml"]
    for name, old, new in cases:
        (tmp_path / name).mkdir(parents=True, exist_ok=True)
        paths.append(_copy_with(tmp_path / name, old, new))
    (tmp_path / "bad").mkdir()
    paths.append(_write(tmp_path / "bad", "league_timezone = "))
    for path in paths:
        with pytest.raises(ConfigError) as ei:
            load_config(path, env)
        assert "SENT-" not in str(ei.value)


@pytest.mark.parametrize("key", ["league_timezone", "display_timezone"])
@pytest.mark.parametrize("bad", ["America", "US"])
def test_oserror_from_zoneinfo_is_config_error(tmp_path: Path, key: str, bad: str) -> None:
    text = BOT_TOML.read_text(encoding="utf-8")
    line = next(ln for ln in text.splitlines() if ln.startswith(key))
    path = _write(tmp_path, text.replace(line, f'{key} = "{bad}"', 1))
    with pytest.raises(ConfigError) as ei:
        load_config(path, {})
    assert str(path) in str(ei.value)
    assert key in str(ei.value)
    assert bad in str(ei.value)
    assert isinstance(ei.value.__cause__, OSError)


def test_missing_players_key(tmp_path: Path) -> None:
    text = BOT_TOML.read_text(encoding="utf-8")
    path = _write(tmp_path, text.split("[[players]]", 1)[0])
    with pytest.raises(ConfigError) as ei:
        load_config(path, {})
    assert str(ei.value) == "missing config key: players"


def test_empty_players_list(tmp_path: Path) -> None:
    text = BOT_TOML.read_text(encoding="utf-8").split("[[players]]", 1)[0]
    path = _write(tmp_path, "players = []\n" + text)
    with pytest.raises(ConfigError) as ei:
        load_config(path, {})
    assert str(ei.value) == "config has no tracked players"


def test_bot_toml_decision_references() -> None:
    lines = BOT_TOML.read_text(encoding="utf-8").splitlines()
    for prefix, ref in [
        ("display_timezone", "(decision D6)"),
        ("season_type", "(decision D9)"),
        ("[posting]", "(decision D4)"),
    ]:
        assert any(ln.startswith(prefix) and ref in ln for ln in lines)


# --- projection-data/05: [backfill] past_seasons ---


def test_committed_config_backfill_past_seasons_is_the_int_3_with_its_comments() -> None:
    cfg = load_config(BOT_TOML, {})
    assert cfg.backfill_past_seasons == 3
    assert type(cfg.backfill_past_seasons) is int
    with BOT_TOML.open("rb") as f:
        assert tomllib.load(f)["backfill"] == {"past_seasons": 3}
    lines = BOT_TOML.read_text(encoding="utf-8").splitlines()
    header = next(ln for ln in lines if ln.startswith("[backfill]"))
    value = next(ln for ln in lines if ln.startswith("past_seasons = 3"))
    assert header.split("#", 1)[1].strip() == "D26"
    assert value.split("#", 1)[1].strip() == "seasons before the current one (Jordan, 2026-12-02)"


def test_missing_backfill_table_is_config_error(tmp_path: Path) -> None:
    text = BOT_TOML.read_text(encoding="utf-8")
    start = text.index("[backfill]")
    end = text.index("[baseline]")
    path = _write(tmp_path, text[:start] + text[end:])
    with pytest.raises(ConfigError) as ei:
        load_config(path, {})
    assert str(ei.value) == "missing config key: backfill"


def test_missing_past_seasons_key_is_config_error(tmp_path: Path) -> None:
    path = _write(tmp_path, _drop_line(BOT_TOML.read_text(encoding="utf-8"), "past_seasons"))
    with pytest.raises(ConfigError) as ei:
        load_config(path, {})
    assert str(ei.value) == "missing config key: backfill.past_seasons"


@pytest.mark.parametrize("value", [0, 1, 2, 3])
def test_past_seasons_from_0_to_3_is_loaded_unchanged(tmp_path: Path, value: int) -> None:
    path = _copy_with(tmp_path, "past_seasons = 3", f"past_seasons = {value}")
    cfg = load_config(path, {})
    assert cfg.backfill_past_seasons == value
    assert type(cfg.backfill_past_seasons) is int


@pytest.mark.parametrize("value", ["-1", "4", "true", "2.0", '"3"'])
def test_bad_past_seasons_is_config_error_naming_the_key_without_env_values(
    tmp_path: Path, value: str
) -> None:
    path = _copy_with(tmp_path, "past_seasons = 3", f"past_seasons = {value}")
    env = {"DISCORD_WEBHOOK_URL": "SENT-hook", "BOT_DB_PATH": "SENT-db"}
    with pytest.raises(ConfigError) as ei:
        load_config(path, env)
    assert "backfill.past_seasons" in str(ei.value)
    assert "SENT-" not in str(ei.value)


def test_bot_config_fields_keep_the_eleven_in_order_then_backfill_past_seasons() -> None:
    fields = dataclasses.fields(BotConfig)
    assert [f.name for f in fields] == [
        "players",
        "league_tz",
        "display_tz",
        "season_type",
        "window_min",
        "window_max",
        "published_model",
        "baseline",
        "db_path",
        "state_branch",
        "discord_webhook_url",
        "backfill_past_seasons",
    ]
    assert fields[-1].type is int
    assert [f.name for f in fields if not f.repr] == ["discord_webhook_url"]
