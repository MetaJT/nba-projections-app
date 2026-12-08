"""Unit tests for the CLI usage rules, config loading and the probe command (no network)."""

import dataclasses
import json
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from conftest import load_workflow, workflow_triggers

from nba_bot import __version__
from nba_bot.cli import main
from nba_bot.clock import SystemClock
from nba_bot.domain import (
    PlayerGameLog,
    PlayerInfo,
    PlayerStatus,
    ScheduledGame,
    Team,
    TeamSeasonStats,
)
from nba_bot.providers.base import ProviderError
from nba_bot.providers.espn_status_provider import EspnStatusProvider
from nba_bot.providers.nba_api_provider import NbaApiStatsProvider

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures"
METHODS = [
    ("get_season_schedule", ScheduledGame),
    ("get_teams", Team),
    ("get_players", PlayerInfo),
    ("get_player_game_logs", PlayerGameLog),
    ("get_team_stats", TeamSeasonStats),
    ("get_statuses", PlayerStatus),
]


def load(rel: str) -> dict[str, Any]:
    body: dict[str, Any] = json.loads((FIX / rel).read_text(encoding="utf-8"))
    return body


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("BOT_CONFIG_PATH", "BOT_DB_PATH", "DISCORD_WEBHOOK_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(ROOT)


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, tuple[object, ...]]]:
    """Patch every fetch method to its fixture and record the calls."""
    seen: list[tuple[str, tuple[object, ...]]] = []

    def fake(name: str, result: object) -> Callable[..., object]:
        def _f(self: object, *args: object) -> object:
            seen.append((name, args))
            return result

        return _f

    for attr, rel in [
        ("fetch_schedule", "nba_api/schedule_league_v2.json"),
        ("fetch_players", "nba_api/common_all_players.json"),
        ("fetch_player_game_logs", "nba_api/league_game_log_players.json"),
    ]:
        monkeypatch.setattr(NbaApiStatsProvider, attr, fake(attr, load(rel)))
    pair = (
        load("nba_api/league_dash_team_stats_advanced.json"),
        load("nba_api/league_dash_team_stats_opponent_per100.json"),
    )
    monkeypatch.setattr(NbaApiStatsProvider, "fetch_team_stats", fake("fetch_team_stats", pair))
    monkeypatch.setattr(
        EspnStatusProvider,
        "fetch_injuries",
        fake("fetch_injuries", load("espn/injuries_mixed.json")),
    )
    monkeypatch.setattr(
        SystemClock, "now", lambda self: datetime.fromisoformat("2026-11-28T18:00:00+00:00")
    )
    return seen


def test_no_args_prints_help_to_stderr(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("BOT_CONFIG_PATH", str(tmp_path / "nope.toml"))
    assert main([]) == 2
    out = capsys.readouterr()
    assert "usage:" in out.err
    assert "config error" not in out.err
    assert out.out == ""


def test_help_and_version(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--help"]) == 0
    assert "usage:" in capsys.readouterr().out
    assert main(["--version"]) == 0
    assert __version__ in capsys.readouterr().out


@pytest.mark.parametrize("argv", [["bogus"], ["probe", "--bogus"]])
def test_usage_errors(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert main(argv) == 2
    assert "usage:" in capsys.readouterr().err


def test_missing_config(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    calls: list[tuple[str, tuple[object, ...]]],
) -> None:
    path = tmp_path / "nope.toml"
    monkeypatch.setenv("BOT_CONFIG_PATH", str(path))
    assert main(["probe"]) == 2
    err = capsys.readouterr().err
    assert err.count("\n") == 1
    assert err.startswith("config error: ")
    assert str(path) in err
    assert "Traceback" not in err
    assert calls == []


def test_bad_timezone(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = (ROOT / "config" / "bot.toml").read_text(encoding="utf-8")
    text = re.sub(r'league_timezone = "[^"]*"', 'league_timezone = "America"', text)
    copy = tmp_path / "bot.toml"
    copy.write_text(text, encoding="utf-8")
    monkeypatch.setenv("BOT_CONFIG_PATH", str(copy))
    assert main(["probe"]) == 2
    err = capsys.readouterr().err
    assert err.count("\n") == 1
    assert err.startswith("config error: ")


@pytest.mark.parametrize("value", [None, "", "   "])
def test_default_config_path(
    value: str | None,
    monkeypatch: pytest.MonkeyPatch,
    calls: list[tuple[str, tuple[object, ...]]],
) -> None:
    if value is not None:
        monkeypatch.setenv("BOT_CONFIG_PATH", value)
    assert main(["probe"]) == 0


def test_config_path_is_stripped(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    calls: list[tuple[str, tuple[object, ...]]],
) -> None:
    text = (ROOT / "config" / "bot.toml").read_text(encoding="utf-8")
    head, _, rest = text.partition("[[players]]")
    first = "[[players]]" + rest.split("[[players]]")[0]
    copy = tmp_path / "bot.toml"
    copy.write_text(head + first, encoding="utf-8")
    monkeypatch.setenv("BOT_CONFIG_PATH", f"  {copy}  ")
    assert main(["probe"]) == 0
    assert "get_statuses: 1 rows" in capsys.readouterr().out


def test_probe_output_and_args(
    capsys: pytest.CaptureFixture[str], calls: list[tuple[str, tuple[object, ...]]]
) -> None:
    assert main(["probe"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 6
    for line, (method, cls) in zip(lines, METHODS, strict=True):
        names = ", ".join(f.name for f in dataclasses.fields(cls))
        assert re.fullmatch(rf"{method}: \d+ rows; fields: {re.escape(names)}", line)
    assert lines[5].startswith("get_statuses: 6 rows;")
    got = dict(calls)
    assert got["fetch_schedule"] == ("2026-27",)
    assert got["fetch_players"] == ("2026-27",)
    assert got["fetch_player_game_logs"] == ("2026-27", "Regular Season")
    assert got["fetch_team_stats"] == ("2026-27", "Regular Season")


def test_save_dir(tmp_path: Path, calls: list[tuple[str, tuple[object, ...]]]) -> None:
    out = tmp_path / "out"
    assert main(["probe", "--save-dir", str(out)]) == 0
    expected = {
        "nba_api/schedule_league_v2.json": load("nba_api/schedule_league_v2.json"),
        "nba_api/common_all_players.json": load("nba_api/common_all_players.json"),
        "nba_api/league_game_log_players.json": load("nba_api/league_game_log_players.json"),
        "nba_api/league_dash_team_stats_advanced.json": load(
            "nba_api/league_dash_team_stats_advanced.json"
        ),
        "nba_api/league_dash_team_stats_opponent_per100.json": load(
            "nba_api/league_dash_team_stats_opponent_per100.json"
        ),
        "espn/injuries.json": load("espn/injuries_mixed.json"),
    }
    found = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    assert found == set(expected)
    for rel, body in expected.items():
        assert json.loads((out / rel).read_text(encoding="utf-8")) == body


def test_game_log_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    calls: list[tuple[str, tuple[object, ...]]],
) -> None:
    def boom(self: object, *args: object) -> object:
        raise ProviderError("down")

    monkeypatch.setattr(NbaApiStatsProvider, "fetch_player_game_logs", boom)
    out = tmp_path / "out"
    assert main(["probe", "--save-dir", str(out)]) == 1
    cap = capsys.readouterr()
    assert cap.err.splitlines() == ["probe failed: get_player_game_logs: down"]
    assert len(cap.out.splitlines()) == 5
    assert len([p for p in out.rglob("*") if p.is_file()]) == 5


def test_espn_failure(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    calls: list[tuple[str, tuple[object, ...]]],
) -> None:
    def boom(self: object) -> object:
        raise ProviderError("espn down")

    monkeypatch.setattr(EspnStatusProvider, "fetch_injuries", boom)
    assert main(["probe"]) == 1
    assert capsys.readouterr().err.splitlines() == ["probe failed: get_statuses: espn down"]


def test_malformed_response_is_reported(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    calls: list[tuple[str, tuple[object, ...]]],
) -> None:
    monkeypatch.setattr(NbaApiStatsProvider, "fetch_players", lambda self, season: {})
    assert main(["probe"]) == 1
    assert "probe failed: get_players:" in capsys.readouterr().err


def test_probe_never_opens_store(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    calls: list[tuple[str, tuple[object, ...]]],
) -> None:
    monkeypatch.setenv("BOT_DB_PATH", str(tmp_path / "missing-dir" / "db.sqlite3"))
    assert main(["probe"]) == 0
    assert not (tmp_path / "missing-dir").exists()


def test_webhook_not_printed(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    calls: list[tuple[str, tuple[object, ...]]],
) -> None:
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://example.invalid/SENTINEL-123")
    assert main(["probe"]) == 0
    cap = capsys.readouterr()
    assert "SENTINEL-123" not in cap.out + cap.err


def test_probe_workflow() -> None:
    probe_path = ROOT / ".github" / "workflows" / "probe.yml"
    text = probe_path.read_text(encoding="utf-8")
    doc = load_workflow(probe_path)
    ci = load_workflow(ROOT / ".github" / "workflows" / "ci.yml")
    assert list(workflow_triggers(doc)) == ["workflow_dispatch"]
    assert doc["permissions"] == {"contents": "read"}
    assert len(doc["jobs"]) == 1
    job = next(iter(doc["jobs"].values()))
    assert job["runs-on"] == "ubuntu-latest"
    assert job["timeout-minutes"] == 20
    uses = {s["uses"] for s in job["steps"] if "uses" in s}
    ci_uses = {s["uses"] for s in next(iter(ci["jobs"].values()))["steps"] if "uses" in s}
    assert uses == ci_uses
    assert any(s.get("with", {}).get("python-version") == "3.12" for s in job["steps"])
    assert any(s.get("run") == "pip install -e ." for s in job["steps"])
    assert job["steps"][-1]["run"] == "python -m nba_bot probe"
    assert "secrets." not in text


def test_readme_and_imports() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "python -m nba_bot probe --save-dir" in readme
    assert "workflow_dispatch" in readme
    source = (ROOT / "nba_bot" / "cli.py").read_text(encoding="utf-8")
    assert not re.search(r"^\s*(import|from)\s+(nba_api|requests)\b", source, re.M)


def probe_err(capsys: pytest.CaptureFixture[str]) -> tuple[int, list[str], str]:
    code = main(["probe"])
    err = capsys.readouterr().err
    return code, err.splitlines(), err


# Probe criterion 7
def test_probe_names_the_type_of_a_non_provider_error(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    calls: list[tuple[str, tuple[object, ...]]],
) -> None:
    def boom(raw: object) -> object:
        raise KeyError("TEAM_ID")

    monkeypatch.setattr("nba_bot.cli.parse_players", boom)
    code, lines, _ = probe_err(capsys)
    assert code == 1
    assert lines == ["probe failed: get_players: KeyError: 'TEAM_ID'"]


# Probe criterion 8
def test_probe_provider_error_line_has_no_type_name(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    calls: list[tuple[str, tuple[object, ...]]],
) -> None:
    def boom(self: object, *args: object) -> object:
        raise ProviderError("down")

    monkeypatch.setattr(NbaApiStatsProvider, "fetch_player_game_logs", boom)
    _, lines, _ = probe_err(capsys)
    assert lines == ["probe failed: get_player_game_logs: down"]


# Probe criterion 9, ProviderError half
def test_probe_provider_error_newlines_become_single_spaces(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    calls: list[tuple[str, tuple[object, ...]]],
) -> None:
    def boom(self: object) -> object:
        raise ProviderError("espn\ndown\r\nagain\rnow")

    monkeypatch.setattr(EspnStatusProvider, "fetch_injuries", boom)
    _, lines, err = probe_err(capsys)
    assert lines == ["probe failed: get_statuses: espn down again now"]
    assert err.count("\n") == 1


# Probe criterion 9, other-exception half
def test_probe_other_error_newlines_become_single_spaces(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    calls: list[tuple[str, tuple[object, ...]]],
) -> None:
    def boom(raw: object, season: str) -> object:
        raise ValueError("bad\ndate")

    monkeypatch.setattr("nba_bot.cli.parse_schedule", boom)
    _, lines, err = probe_err(capsys)
    assert lines == ["probe failed: get_season_schedule: ValueError: bad date"]
    assert err.count("\n") == 1
