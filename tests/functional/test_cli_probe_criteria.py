"""Validator tests for ticket data-providers/06 (probe command, usage rule, config errors).

Each test names the acceptance criterion it checks. Provider fetch methods are replaced with
saved fixtures; nothing touches the network, the store, or Discord.
"""

from __future__ import annotations

import ast
import dataclasses
import json
import shutil
import sqlite3
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from conftest import load_workflow, workflow_triggers

import nba_bot.cli as cli_mod
from nba_bot import __version__
from nba_bot.cli import main
from nba_bot.clock import SystemClock
from nba_bot.config import load_config
from nba_bot.domain import (
    PlayerGameLog,
    PlayerInfo,
    PlayerPosition,
    PlayerStatus,
    ScheduledGame,
    Team,
    TeamSeasonStats,
)
from nba_bot.providers.base import ProviderError
from nba_bot.providers.espn_status_provider import EspnStatusProvider, parse_injuries
from nba_bot.providers.nba_api_provider import (
    NbaApiStatsProvider,
    parse_player_game_logs,
    parse_player_positions,
    parse_players,
    parse_position,
    parse_schedule,
    parse_team_stats,
    parse_teams,
)

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures"
NOW = datetime(2026, 11, 28, 18, 0, tzinfo=UTC)
SENTINEL = "https://discord.example/api/webhooks/SENTINEL-SECRET-123"
METHODS = [
    ("get_season_schedule", ScheduledGame),
    ("get_teams", Team),
    ("get_players", PlayerInfo),
    ("get_player_game_logs", PlayerGameLog),
    ("get_team_stats", TeamSeasonStats),
    ("get_player_positions(2026-27)", PlayerPosition),
    ("get_player_positions(2023-24)", PlayerPosition),
    ("get_statuses", PlayerStatus),
]
SAVED = {
    "nba_api/player_index.json",
    "nba_api/player_index_2023-24.json",
    "nba_api/schedule_league_v2.json",
    "nba_api/common_all_players.json",
    "nba_api/league_game_log_players.json",
    "nba_api/league_dash_team_stats_advanced.json",
    "nba_api/league_dash_team_stats_opponent_per100.json",
    "espn/injuries.json",
}

Calls = list[tuple[str, tuple[Any, ...]]]


def load(rel: str) -> Any:  # noqa: ANN401
    return json.loads((FIX / rel).read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("BOT_CONFIG_PATH", "BOT_DB_PATH", "BOT_STATE_BRANCH", "DISCORD_WEBHOOK_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(ROOT)


@pytest.fixture
def store_trap(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record any attempt to open sqlite or build the store."""
    opened: list[str] = []
    real = sqlite3.connect

    def trap(*a: Any, **k: Any) -> Any:  # noqa: ANN401
        opened.append("sqlite3.connect")
        return real(*a, **k)

    monkeypatch.setattr(sqlite3, "connect", trap)
    import nba_bot.storage.sqlite_store as ss

    orig_init = ss.SqliteStore.__init__

    def init(self: Any, *a: Any, **k: Any) -> None:  # noqa: ANN401
        opened.append("SqliteStore")
        orig_init(self, *a, **k)

    monkeypatch.setattr(ss.SqliteStore, "__init__", init)
    return opened


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> Calls:
    seen: Calls = []

    def fake(name: str, result: Any) -> Callable[..., Any]:  # noqa: ANN401
        def _f(self: object, *args: Any) -> Any:  # noqa: ANN401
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
    real_teams = NbaApiStatsProvider.fetch_teams

    def teams(self: NbaApiStatsProvider) -> Any:  # noqa: ANN401
        seen.append(("fetch_teams", ()))
        return real_teams(self)

    monkeypatch.setattr(NbaApiStatsProvider, "fetch_teams", teams)

    def fetch_player_positions(self: object, season: str) -> Any:  # noqa: ANN401
        seen.append(("fetch_player_positions", (season,)))
        return load(
            "nba_api/player_index_2023-24.json"
            if season == "2023-24"
            else "nba_api/player_index.json"
        )

    monkeypatch.setattr(NbaApiStatsProvider, "fetch_player_positions", fetch_player_positions)
    monkeypatch.setattr(SystemClock, "now", lambda self: NOW)
    return seen


def raising(exc: Exception) -> Callable[..., Any]:
    def _f(self: object, *args: Any) -> Any:  # noqa: ANN401
        raise exc

    return _f


# ---- Usage (R9) ----------------------------------------------------------------------


def test_c1_main_no_args_usage_to_stderr_exit_2_builds_nothing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    store_trap: list[str],
    calls: Calls,
) -> None:
    """Criterion 1 (and design 4.10): main([]) loads no config, opens no store."""
    monkeypatch.setenv("BOT_CONFIG_PATH", str(tmp_path / "nope.toml"))

    def boom(*a: Any, **k: Any) -> Any:  # noqa: ANN401
        raise AssertionError("load_config must not be called for main([])")

    monkeypatch.setattr(cli_mod, "load_config", boom)
    assert main([]) == 2
    out = capsys.readouterr()
    assert "usage:" in out.err
    assert "config error" not in out.err
    assert out.out == ""
    assert store_trap == []
    assert calls == []


def test_c2_help_and_version_exit_0_on_stdout(capsys: pytest.CaptureFixture[str]) -> None:
    """Criterion 2."""
    assert main(["--help"]) == 0
    got = capsys.readouterr()
    assert "usage:" in got.out
    assert main(["--version"]) == 0
    got = capsys.readouterr()
    assert __version__ in got.out


@pytest.mark.parametrize("argv", [["bogus"], ["probe", "--bogus"]])
def test_c3_usage_errors_return_2_with_usage_on_stderr(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 3: returns 2 (does not raise SystemExit)."""
    assert main(argv) == 2
    got = capsys.readouterr()
    assert "usage:" in got.err
    assert got.out == ""


# ---- Config (R12, R8) ----------------------------------------------------------------


def test_c4_missing_config_one_line_exit_2_no_fetch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    calls: Calls,
) -> None:
    """Criterion 4."""
    path = tmp_path / "nope.toml"
    monkeypatch.setenv("BOT_CONFIG_PATH", str(path))
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", SENTINEL)
    assert main(["probe"]) == 2
    err = capsys.readouterr().err
    lines = err.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("config error: ")
    assert str(path) in lines[0]
    assert "Traceback" not in err
    assert SENTINEL not in err
    assert calls == []


def test_c5_bad_timezone_is_config_error_exit_2(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    calls: Calls,
) -> None:
    """Criterion 5 (R17 through the CLI)."""
    text = (ROOT / "config" / "bot.toml").read_text(encoding="utf-8")
    assert 'league_timezone = "America/New_York"' in text
    bad = tmp_path / "bad.toml"
    bad.write_text(
        text.replace('league_timezone = "America/New_York"', 'league_timezone = "America"'),
        encoding="utf-8",
    )
    monkeypatch.setenv("BOT_CONFIG_PATH", str(bad))
    assert main(["probe"]) == 2
    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("config error: ")
    assert calls == []


@pytest.mark.parametrize("value", [None, "", "   "])
def test_c6_unset_empty_whitespace_use_default_config(
    value: str | None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    calls: Calls,
) -> None:
    """Criterion 6: unset, empty and whitespace-only all mean config/bot.toml."""
    if value is not None:
        monkeypatch.setenv("BOT_CONFIG_PATH", value)
    assert main(["probe"]) == 0
    assert "get_statuses: 6 rows" in capsys.readouterr().out


def test_c6_padded_path_is_stripped_and_copy_loaded(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    calls: Calls,
) -> None:
    """Criterion 6 (padded path): a one-player copy gives get_statuses: 1 rows."""
    text = (ROOT / "config" / "bot.toml").read_text(encoding="utf-8")
    head, _, first = text.partition("[[players]]")
    one = first.split("[[players]]")[0]
    copy_path = tmp_path / "one.toml"
    copy_path.write_text(head + "[[players]]" + one, encoding="utf-8")
    assert len(load_config(copy_path, {}).players) == 1
    monkeypatch.setenv("BOT_CONFIG_PATH", f"  {copy_path}  ")
    assert main(["probe"]) == 0
    assert "get_statuses: 1 rows" in capsys.readouterr().out


# ---- Probe ---------------------------------------------------------------------------


def _position_line(season: str, raw: dict[str, Any]) -> str:
    """Build a get_player_positions line by hand from a raw PlayerIndex response (Scope item 3)."""
    result_set = next(r for r in raw["resultSets"] if r["name"] == "PlayerIndex")
    col = result_set["headers"].index("POSITION")
    texts = [json.dumps(row[col]) for row in result_set["rowSet"]]
    counts: dict[str, int] = {}
    for text in texts:
        counts[text] = counts.get(text, 0) + 1
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    unparsed = sum(1 for row in result_set["rowSet"] if parse_position(row[col] or "") == ())
    names = ", ".join(f.name for f in dataclasses.fields(PlayerPosition))
    listed = ", ".join(f"{t}={n}" for t, n in ordered)
    return (
        f"get_player_positions({season}): {len(parse_player_positions(raw, season))} rows; "
        f"fields: {names}; positions: {listed}; unparsed: {unparsed}"
    )


def _expected_lines() -> list[str]:
    cfg = load_config(ROOT / "config" / "bot.toml", {})
    season = "2026-27"
    teams = parse_teams(NbaApiStatsProvider().fetch_teams())
    by_abbr = {t.abbr: t.team_id for t in teams}
    adv = load("nba_api/league_dash_team_stats_advanced.json")
    opp = load("nba_api/league_dash_team_stats_opponent_per100.json")
    rows: dict[str, Sequence[object]] = {
        "get_season_schedule": parse_schedule(load("nba_api/schedule_league_v2.json"), season),
        "get_teams": teams,
        "get_players": parse_players(load("nba_api/common_all_players.json")),
        "get_player_game_logs": parse_player_game_logs(
            load("nba_api/league_game_log_players.json"), season, by_abbr
        ),
        "get_team_stats": parse_team_stats(adv, opp, season),
        "get_statuses": list(
            parse_injuries(load("espn/injuries_mixed.json"), cfg.players, NOW).values()
        ),
    }
    out = []
    for name, element in METHODS:
        if name == "get_player_positions(2026-27)":
            out.append(_position_line("2026-27", load("nba_api/player_index.json")))
            continue
        if name == "get_player_positions(2023-24)":
            out.append(_position_line("2023-24", load("nba_api/player_index_2023-24.json")))
            continue
        names = ", ".join(f.name for f in dataclasses.fields(element))
        out.append(f"{name}: {len(rows[name])} rows; fields: {names}")
    return out


def test_c7_probe_prints_one_line_per_step_in_order(
    capsys: pytest.CaptureFixture[str], calls: Calls
) -> None:
    """Criterion 7."""
    assert main(["probe"]) == 0
    out = capsys.readouterr().out
    got = [ln for ln in out.splitlines() if ln.split(":")[0] in dict(METHODS)]
    assert got == _expected_lines()
    assert got[-1].startswith("get_statuses: 6 rows")


def test_c7_each_networked_fetch_called_exactly_once(
    capsys: pytest.CaptureFixture[str], calls: Calls
) -> None:
    """Scope item 3: each networked source is fetched once.

    fetch_teams reads the local static nba_api table (no network); the game-log parser
    reuses it internally, so up to two local reads are tolerated.
    """
    assert main(["probe"]) == 0
    names = [c[0] for c in calls]
    assert [c[1] for c in calls if c[0] == "fetch_player_positions"] == [
        ("2026-27",),
        ("2023-24",),
    ]
    for n in (
        "fetch_schedule",
        "fetch_players",
        "fetch_player_game_logs",
        "fetch_team_stats",
        "fetch_injuries",
    ):
        assert names.count(n) == 1, n
    assert 1 <= names.count("fetch_teams") <= 2


def test_c8_season_season_type_and_players_come_from_clock_and_config(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    calls: Calls,
) -> None:
    """Criterion 8."""
    parsed: list[tuple[Any, ...]] = []
    real = parse_injuries

    def spy(raw: Any, players: Any, fetched_at: Any) -> Any:  # noqa: ANN401
        parsed.append((tuple(p.id for p in players), fetched_at))
        return real(raw, players, fetched_at)

    monkeypatch.setattr("nba_bot.cli.parse_injuries", spy)
    assert main(["probe"]) == 0
    by = {n: a for n, a in calls}
    assert by["fetch_schedule"] == ("2026-27",)
    assert by["fetch_players"] == ("2026-27",)
    assert by["fetch_player_game_logs"] == ("2026-27", "Regular Season")
    assert by["fetch_team_stats"] == ("2026-27", "Regular Season")
    cfg = load_config(ROOT / "config" / "bot.toml", {})
    assert len(parsed) == 1
    assert parsed[0][0] == tuple(p.id for p in cfg.players)
    assert len(parsed[0][0]) == 6


def test_c8_espn_provider_built_with_the_clock(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], calls: Calls
) -> None:
    """Design 4.10: EspnStatusProvider is built with the clock."""
    seen: list[Any] = []
    orig = EspnStatusProvider.__init__

    def init(self: Any, clock: Any, *a: Any, **k: Any) -> None:  # noqa: ANN401
        seen.append(clock)
        orig(self, clock, *a, **k)

    monkeypatch.setattr(EspnStatusProvider, "__init__", init)
    assert main(["probe"]) == 0
    assert len(seen) == 1
    assert isinstance(seen[0], SystemClock)


def test_c9_save_dir_writes_exactly_the_eight_raw_files(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], calls: Calls
) -> None:
    """Criterion 9."""
    out = tmp_path / "out"
    assert not out.exists()
    assert main(["probe", "--save-dir", str(out)]) == 0
    files = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    assert files == SAVED
    for rel in sorted(SAVED):
        expected = "espn/injuries_mixed.json" if rel == "espn/injuries.json" else rel
        assert json.loads((out / rel).read_text()) == load(expected), rel


def test_c9_no_save_dir_writes_no_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    calls: Calls,
) -> None:
    """Criterion 9 (negative): without --save-dir nothing is written to the working dir."""
    monkeypatch.chdir(tmp_path)
    shutil.copytree(ROOT / "config", tmp_path / "config")
    before = {p for p in tmp_path.rglob("*")}
    assert main(["probe"]) == 0
    assert {p for p in tmp_path.rglob("*")} == before


def test_c10_game_log_failure_reports_continues_and_exits_1(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    calls: Calls,
) -> None:
    """Criterion 10."""
    monkeypatch.setattr(
        NbaApiStatsProvider, "fetch_player_game_logs", raising(ProviderError("down"))
    )
    d = tmp_path / "d"
    assert main(["probe", "--save-dir", str(d)]) == 1
    got = capsys.readouterr()
    assert got.err.splitlines() == ["probe failed: get_player_game_logs: down"]
    assert "Traceback" not in got.err
    step_lines = [ln for ln in got.out.splitlines() if ln.split(":")[0] in dict(METHODS)]
    assert [ln.split(":")[0] for ln in step_lines] == [
        m for m, _ in METHODS if m != "get_player_game_logs"
    ]
    files = {p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file()}
    assert files == SAVED - {"nba_api/league_game_log_players.json"}


def test_c11_espn_outage_is_reported_not_unknown(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], calls: Calls
) -> None:
    """Criterion 11."""
    monkeypatch.setattr(EspnStatusProvider, "fetch_injuries", raising(ProviderError("espn down")))
    assert main(["probe"]) == 1
    got = capsys.readouterr()
    assert got.err.splitlines() == ["probe failed: get_statuses: espn down"]
    assert not any(ln.startswith("get_statuses:") for ln in got.out.splitlines())


def test_c12_probe_never_opens_store(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    calls: Calls,
    store_trap: list[str],
) -> None:
    """Criterion 12 (proved with traps on sqlite3.connect and SqliteStore)."""
    missing = tmp_path / "missing-dir"
    monkeypatch.setenv("BOT_DB_PATH", str(missing / "db.sqlite3"))
    assert main(["probe", "--save-dir", str(tmp_path / "o")]) == 0
    assert not missing.exists()
    assert store_trap == []


def test_c13_webhook_and_env_values_never_printed_or_saved(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    calls: Calls,
) -> None:
    """Criterion 13 (also stdlib logging output and saved files)."""
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", SENTINEL)
    monkeypatch.setenv("BOT_STATE_BRANCH", "branch-SENTINEL-XYZ")
    d = tmp_path / "o"
    assert main(["probe", "--save-dir", str(d)]) == 0
    got = capsys.readouterr()
    for text in (got.out, got.err):
        assert SENTINEL not in text
        assert "SENTINEL-SECRET" not in text
        assert "branch-SENTINEL-XYZ" not in text
    for p in d.rglob("*"):
        if p.is_file():
            body = p.read_text()
            assert "SENTINEL-SECRET" not in body
            assert "branch-SENTINEL-XYZ" not in body


def test_c13_webhook_not_leaked_on_failure_paths(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    calls: Calls,
) -> None:
    """Criterion 13 on the failure paths (config error and a failed step)."""
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", SENTINEL)
    monkeypatch.setenv("BOT_CONFIG_PATH", str(tmp_path / "nope.toml"))
    assert main(["probe"]) == 2
    got = capsys.readouterr()
    assert "SENTINEL-SECRET" not in got.out + got.err
    monkeypatch.delenv("BOT_CONFIG_PATH")
    monkeypatch.setattr(EspnStatusProvider, "fetch_injuries", raising(ProviderError("espn down")))
    assert main(["probe"]) == 1
    got = capsys.readouterr()
    assert "SENTINEL-SECRET" not in got.out + got.err


def test_logging_is_configured_at_info_to_stdout(
    monkeypatch: pytest.MonkeyPatch, calls: Calls
) -> None:
    """Scope item 4: a subcommand configures stdlib logging at INFO on stdout."""
    import logging
    import sys

    captured: dict[str, Any] = {}

    def fake_basic(**kw: Any) -> None:  # noqa: ANN401
        captured.update(kw)

    monkeypatch.setattr(logging, "basicConfig", fake_basic)
    assert main(["probe"]) == 0
    assert captured.get("level") == logging.INFO
    assert captured.get("stream") is sys.stdout


# ---- Workflow and docs ---------------------------------------------------------------


def _wf(name: str) -> dict[Any, Any]:
    return load_workflow(ROOT / ".github" / "workflows" / name)


def test_c14_probe_workflow_shape() -> None:
    """Criterion 14 (note `on` parses as True under YAML 1.1)."""
    wf = _wf("probe.yml")
    assert list(workflow_triggers(wf)) == ["workflow_dispatch"]
    assert wf["permissions"] == {"contents": "read"}
    assert len(wf["jobs"]) == 1
    job = next(iter(wf["jobs"].values()))
    assert job["runs-on"] == "ubuntu-latest"
    assert job["timeout-minutes"] == 20
    ci_steps = next(iter(_wf("ci.yml")["jobs"].values()))["steps"]

    def use(steps: list[dict[str, Any]], prefix: str) -> str:
        return next(str(s["uses"]) for s in steps if s.get("uses", "").startswith(prefix))

    steps = job["steps"]
    for prefix in ("actions/checkout", "actions/setup-python"):
        assert use(steps, prefix) == use(ci_steps, prefix)
    setup = next(s for s in steps if s.get("uses", "").startswith("actions/setup-python"))
    assert setup["with"]["python-version"] == "3.12"
    runs = [s["run"].strip() for s in steps if "run" in s]
    assert "pip install -e ." in runs
    assert steps[-1]["run"].strip() == "python -m nba_bot probe"
    assert "secrets." not in (ROOT / ".github" / "workflows" / "probe.yml").read_text()


def test_c14_probe_workflow_no_secrets_env_artifacts_or_untrusted_inline() -> None:
    """Design 7.1 / blast radius: no secret env, no upload, no ${{ }} in run:."""
    wf = _wf("probe.yml")
    job = next(iter(wf["jobs"].values()))
    for scope in (wf, job, *job["steps"]):
        env = scope.get("env") or {}
        assert not any("secret" in str(v).lower() for v in env.values())
    for s in job["steps"]:
        assert "upload-artifact" not in s.get("uses", "")
        if "run" in s:
            assert "${{" not in s["run"]
        assert "secrets" not in json.dumps(s)
    assert "schedule" not in json.dumps(wf)


def test_c15_readme_has_probe_section() -> None:
    """Criterion 15."""
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    sections = text.split("\n#")
    hits = [
        s
        for s in sections
        if "python -m nba_bot probe --save-dir" in s
        and ("workflow_dispatch" in s or "Run workflow" in s)
    ]
    assert hits


def test_c16_cli_imports_neither_nba_api_nor_requests() -> None:
    """Criterion 16 (AST scan of imports)."""
    tree = ast.parse((ROOT / "nba_bot" / "cli.py").read_text(encoding="utf-8"))
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            roots.add(node.module.split(".")[0])
    assert not roots & {"nba_api", "requests"}
