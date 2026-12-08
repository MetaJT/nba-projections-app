"""Validator tests for ticket core/12 (config failures, hidden webhook repr, no players,
store COMMIT rollback). Each test names the acceptance criterion it checks.
"""

from __future__ import annotations

import dataclasses
import os
import re
import sqlite3
import subprocess
import sys
import tomllib
import zoneinfo
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from nba_bot.config import BotConfig, ConfigError, load_config
from nba_bot.domain import PostKind, PostStatus, Team
from nba_bot.storage.base import PostRecord, StoreError
from nba_bot.storage.sqlite_store import SqliteStore

ROOT = Path(__file__).resolve().parents[2]
BOT_TOML = ROOT / "config" / "bot.toml"
SENTINEL_URL = "https://example.invalid/hook/SENTINEL-xyz"
T = datetime(2026, 11, 27, 23, 35, tzinfo=UTC)

# config/bot.toml as parsed before ticket 12 (commit 073ed07), for criterion 15.
OLD_PARSED = {
    "league_timezone": "America/New_York",
    "display_timezone": "America/New_York",
    "season_type": "Regular Season",
    "posting": {"window_min_minutes": 45, "window_max_minutes": 75},
    "model": {"published": "baseline"},
    "backfill": {"past_seasons": 3},
    "baseline": {
        "version": "1.0.0",
        "window_weights": {"last5": 0.5, "last15": 0.3, "season": 0.2},
        "back_to_back_minutes_factor": 0.96,
        "defense_shrink": 0.5,
        "pace_shrink": 1.0,
    },
    "players": [
        {"id": 1629029, "name": "Luka Dončić", "status_names": ["Luka Doncic", "Luka Dončić"]},
        {"id": 1641705, "name": "Victor Wembanyama", "status_names": ["Victor Wembanyama"]},
        {"id": 1628369, "name": "Jayson Tatum", "status_names": ["Jayson Tatum"]},
        {
            "id": 203507,
            "name": "Giannis Antetokounmpo",
            "status_names": ["Giannis Antetokounmpo"],
        },
        {
            "id": 1628983,
            "name": "Shai Gilgeous-Alexander",
            "status_names": ["Shai Gilgeous-Alexander"],
        },
        {"id": 203999, "name": "Nikola Jokić", "status_names": ["Nikola Jokic", "Nikola Jokić"]},
    ],
}


def _text() -> str:
    return BOT_TOML.read_text(encoding="utf-8")


def _variant(tmp_path: Path, text: str, name: str = "bot.toml") -> Path:
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def _replace_line(text: str, key: str, new_line: str) -> str:
    out, hit = [], False
    for line in text.splitlines(keepends=True):
        if re.match(rf"\s*{key}\s*=", line):
            out.append(new_line + "\n")
            hit = True
        else:
            out.append(line)
    assert hit
    return "".join(out)


def _strip_players(text: str) -> str:
    """Remove every [[players]] table (they are the last section of the file)."""
    idx = text.index("[[players]]")
    return text[:idx]


# ---- R12: file and TOML failures (criteria 1 to 4) ----


def test_criterion_1_missing_file(tmp_path: Path) -> None:
    path = tmp_path / "absent.toml"
    with pytest.raises(ConfigError) as info:
        load_config(path, {})
    assert str(path) in str(info.value)
    assert isinstance(info.value.__cause__, FileNotFoundError)


def test_criterion_2_path_is_a_directory(tmp_path: Path) -> None:
    path = tmp_path / "adir"
    path.mkdir()
    with pytest.raises(ConfigError) as info:
        load_config(path, {})
    assert str(path) in str(info.value)
    assert isinstance(info.value.__cause__, OSError)


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")
def test_criterion_3_unreadable_file(tmp_path: Path) -> None:
    path = _variant(tmp_path, _text())
    path.chmod(0o000)
    try:
        with pytest.raises(ConfigError) as info:
            load_config(path, {})
    finally:
        path.chmod(0o600)
    assert str(path) in str(info.value)
    assert isinstance(info.value.__cause__, PermissionError)


def test_criterion_4_invalid_toml(tmp_path: Path) -> None:
    path = _variant(tmp_path, "league_timezone = \n")
    with pytest.raises(ConfigError) as info:
        load_config(path, {})
    assert str(path) in str(info.value)
    assert isinstance(info.value.__cause__, tomllib.TOMLDecodeError)


# ---- R12: time-zone failures (criteria 5 to 7) ----


def test_criterion_5_unknown_league_timezone(tmp_path: Path) -> None:
    text = _replace_line(_text(), "league_timezone", 'league_timezone = "America/Nowhere"')
    path = _variant(tmp_path, text)
    with pytest.raises(ConfigError) as info:
        load_config(path, {})
    msg = str(info.value)
    assert str(path) in msg
    assert "league_timezone" in msg
    assert "America/Nowhere" in msg
    assert isinstance(info.value.__cause__, zoneinfo.ZoneInfoNotFoundError)


def test_criterion_6_unknown_display_timezone(tmp_path: Path) -> None:
    text = _replace_line(_text(), "display_timezone", 'display_timezone = "America/Nowhere"')
    path = _variant(tmp_path, text)
    with pytest.raises(ConfigError) as info:
        load_config(path, {})
    msg = str(info.value)
    assert str(path) in msg
    assert "display_timezone" in msg
    assert isinstance(info.value.__cause__, zoneinfo.ZoneInfoNotFoundError)


@pytest.mark.parametrize(
    ("key", "value"),
    [("league_timezone", ""), ("display_timezone", "../etc")],
)
def test_criterion_7_value_error_timezones(tmp_path: Path, key: str, value: str) -> None:
    text = _replace_line(_text(), key, f'{key} = "{value}"')
    path = _variant(tmp_path, text)
    with pytest.raises(ConfigError) as info:
        load_config(path, {})
    assert str(path) in str(info.value)
    assert key in str(info.value)
    assert isinstance(info.value.__cause__, ValueError)


# ---- R13: webhook URL hidden (criteria 8 to 10) ----


def test_criterion_8_repr_and_str_hide_webhook() -> None:
    config = load_config(BOT_TOML, {"DISCORD_WEBHOOK_URL": SENTINEL_URL})
    for text in (repr(config), str(config)):
        assert "SENTINEL-xyz" not in text
        assert "discord_webhook_url" not in text
    assert config.discord_webhook_url == SENTINEL_URL


def test_criterion_9_no_error_message_contains_env_values(tmp_path: Path) -> None:
    env = {
        "DISCORD_WEBHOOK_URL": "SENTINEL-webhook-111",
        "BOT_DB_PATH": "SENTINEL-db-222",
        "BOT_CONFIG_PATH": "SENTINEL-cfg-333",
        "BOT_STATE_BRANCH": "SENTINEL-branch-444",
    }
    base = _text()
    no_model = re.sub(r"\[model\]\npublished = \"baseline\"\n", "", base)
    assert no_model != base
    cases: dict[str, str | Path] = {
        "missing_file": tmp_path / "absent.toml",
        "invalid_toml": "league_timezone = \n",
        "bad_league_tz": _replace_line(base, "league_timezone", 'league_timezone = "Nope/Zone"'),
        "no_players_key": _strip_players(base),
        "empty_players": "players = []\n" + _strip_players(base),
        "no_model": no_model,
        "weights_0_9": base.replace("season = 0.2", "season = 0.1"),
        "window_inverted": _replace_line(
            _replace_line(base, "window_min_minutes", "window_min_minutes = 75"),
            "window_max_minutes",
            "window_max_minutes = 45",
        ),
    }
    for name, case in cases.items():
        path = case if isinstance(case, Path) else _variant(tmp_path, case, f"{name}.toml")
        with pytest.raises(ConfigError) as info:
            load_config(path, env)
        for value in env.values():
            assert value not in str(info.value), name


def test_criterion_10_only_webhook_field_hidden_from_repr() -> None:
    for f in dataclasses.fields(BotConfig):
        assert f.repr is (f.name != "discord_webhook_url"), f.name


# ---- other ConfigError rules (criteria 11, 12) ----


def test_criterion_11_missing_key_unchanged(tmp_path: Path) -> None:
    text = re.sub(r"\[model\]\npublished = \"baseline\"\n", "", _text())
    with pytest.raises(ConfigError) as info:
        load_config(_variant(tmp_path, text), {})
    assert str(info.value) == "missing config key: model"
    assert info.value.__cause__ is None


def test_criterion_12_committed_config_values_unchanged() -> None:
    c = load_config(BOT_TOML, {})
    assert [(p.id, p.name) for p in c.players] == [
        (1629029, "Luka Dončić"),
        (1641705, "Victor Wembanyama"),
        (1628369, "Jayson Tatum"),
        (203507, "Giannis Antetokounmpo"),
        (1628983, "Shai Gilgeous-Alexander"),
        (203999, "Nikola Jokić"),
    ]
    assert c.league_tz.key == "America/New_York"
    assert c.display_tz.key == "America/New_York"
    assert c.window_min.total_seconds() == 45 * 60
    assert c.window_max.total_seconds() == 75 * 60
    assert c.db_path == Path("state/nba_bot.sqlite3")
    assert c.state_branch == "bot-data"
    assert c.discord_webhook_url is None


# ---- R14: no tracked players (criteria 13, 14) ----


def test_criterion_13_no_players_key(tmp_path: Path) -> None:
    path = _variant(tmp_path, _strip_players(_text()))
    with pytest.raises(ConfigError) as info:
        load_config(path, {})
    assert str(info.value) == "missing config key: players"


def test_criterion_14_empty_players_list(tmp_path: Path) -> None:
    path = _variant(tmp_path, "players = []\n" + _strip_players(_text()))
    with pytest.raises(ConfigError) as info:
        load_config(path, {})
    assert str(info.value) == "config has no tracked players"


# ---- config/bot.toml comments (criterion 15) ----


def test_criterion_15_comments_restored_and_values_unchanged() -> None:
    lines = _text().splitlines()

    def line(prefix: str) -> str:
        return next(ln for ln in lines if ln.startswith(prefix))

    assert "(decision D6)" in line("display_timezone")
    assert "(decision D9)" in line("season_type")
    assert "(decision D4)" in line("[posting]")
    assert tomllib.loads(_text()) == OLD_PARSED


# ---- store transactions (criteria 16 to 20) ----


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return tmp_path / "bot.db"


@pytest.fixture
def store(db: Path) -> Iterator[SqliteStore]:
    s = SqliteStore(db)
    yield s
    s.close()


@pytest.fixture
def reader(db: Path, store: SqliteStore) -> Iterator[sqlite3.Connection]:
    """A second connection holding a read lock; the store's busy timeout is lowered to 0."""
    store._conn.execute("PRAGMA busy_timeout = 0")
    conn = sqlite3.connect(str(db), isolation_level=None)
    conn.execute("BEGIN")
    conn.execute("SELECT * FROM posts").fetchall()
    conn.execute("SELECT * FROM teams").fetchall()
    yield conn
    if conn.in_transaction:
        conn.execute("ROLLBACK")
    conn.close()


def _post(key: str = "pregame:g1:1") -> PostRecord:
    return PostRecord(
        post_key=key,
        kind=PostKind.PREGAME,
        content="c",
        status=PostStatus.CLAIMED,
        run_id="100-1",
        claimed_at=T,
    )


def test_criterion_16_claim_post_commit_failure_rolls_back(
    store: SqliteStore, reader: sqlite3.Connection
) -> None:
    with pytest.raises(StoreError) as exc:
        store.claim_post(_post())
    assert isinstance(exc.value.__cause__, sqlite3.OperationalError)
    assert store._conn.in_transaction is False
    assert store.get_post("pregame:g1:1") is None


def test_criterion_17_upsert_teams_commit_failure_rolls_back(
    store: SqliteStore, reader: sqlite3.Connection
) -> None:
    with pytest.raises(StoreError) as exc:
        store.upsert_teams([Team(7, "AAA", "A")])
    assert isinstance(exc.value.__cause__, sqlite3.OperationalError)
    assert store._conn.in_transaction is False
    assert store.get_team(7) is None


def test_criterion_18_claim_succeeds_after_lock_released(
    store: SqliteStore, reader: sqlite3.Connection, db: Path
) -> None:
    with pytest.raises(StoreError) as exc:
        store.claim_post(_post())
    assert isinstance(exc.value.__cause__, sqlite3.OperationalError)
    reader.execute("ROLLBACK")
    assert store.claim_post(_post()) is True
    fresh = sqlite3.connect(str(db))
    try:
        rows = fresh.execute("SELECT post_key FROM posts").fetchall()
    finally:
        fresh.close()
    assert rows == [("pregame:g1:1",)]


def test_criterion_19_body_failure_still_rolls_back(store: SqliteStore) -> None:
    with pytest.raises(StoreError) as exc:
        store.upsert_teams([Team(1, "AAA", "A"), Team(2, None, "B")])  # type: ignore[arg-type]
    assert isinstance(exc.value.__cause__, sqlite3.IntegrityError)
    assert store._conn.in_transaction is False
    assert store.get_team(1) is None


def test_criterion_20_busy_timeout_is_5000(db: Path) -> None:
    s = SqliteStore(db)
    try:
        assert s._conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    finally:
        s.close()


# ---- gates (criterion 21) ----
# pytest and the 80% coverage gate are the run itself (CI enforces them); lint, format and
# types are checked here by running the tools over the repo.


@pytest.mark.parametrize(
    "tool_args",
    [["ruff", "check", "."], ["ruff", "format", "--check", "."], ["mypy"]],
    ids=["ruff-check", "ruff-format", "mypy"],
)
def test_criterion_21_lint_format_and_types_pass(tool_args: list[str]) -> None:
    result = subprocess.run(
        [sys.executable, "-m", *tool_args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
