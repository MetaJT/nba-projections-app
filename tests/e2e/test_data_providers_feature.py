"""End-to-end checks for the data-providers feature, with no network.

`ingest` and `probe` run through the real CLI (main(), and a subprocess), the real
config/bot.toml, the real SqliteStore file under tmp_path, the real NbaApiStatsProvider and
EspnStatusProvider parsers. Only the fetch layer (the `fetch_*` methods) returns the saved
fixtures in tests/fixtures/.
"""

import ast
import json
import subprocess
import sys
import textwrap
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import load_workflow, workflow_triggers

from nba_bot import cli
from nba_bot.clock import FixedClock
from nba_bot.config import load_config
from nba_bot.providers.base import ProviderError
from nba_bot.providers.espn_status_provider import EspnStatusProvider
from nba_bot.providers.nba_api_provider import NbaApiStatsProvider
from nba_bot.seasons import nba_date, season_for
from nba_bot.storage.sqlite_store import SqliteStore

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures"
T0 = datetime(2026, 11, 28, 15, 0, tzinfo=UTC)
SEASON = "2026-27"


def load(rel: str) -> dict[str, Any]:
    body: dict[str, Any] = json.loads((FIX / rel).read_text(encoding="utf-8"))
    return body


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FixedClock:
    for name in ("BOT_CONFIG_PATH", "DISCORD_WEBHOOK_URL"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "state").mkdir()  # SqliteStore does not create the parent directory
    monkeypatch.setenv("BOT_DB_PATH", str(tmp_path / "state" / "bot.sqlite3"))
    monkeypatch.chdir(ROOT)
    fixed = FixedClock(T0)
    monkeypatch.setattr(cli, "SystemClock", lambda: fixed)
    return fixed


@pytest.fixture
def fetches(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace only the fetch layer with the saved fixtures; record the calls."""
    calls: list[str] = []

    def rec(name: str, body: object) -> Callable[..., object]:
        def fetch(*_a: object, **_k: object) -> object:
            calls.append(name)
            return body

        return fetch

    nba = NbaApiStatsProvider
    monkeypatch.setattr(
        nba, "fetch_schedule", rec("schedule", load("nba_api/schedule_league_v2.json"))
    )
    monkeypatch.setattr(
        nba, "fetch_players", rec("players", load("nba_api/common_all_players.json"))
    )
    monkeypatch.setattr(
        nba, "fetch_player_game_logs", rec("logs", load("nba_api/league_game_log_players.json"))
    )
    monkeypatch.setattr(
        nba,
        "fetch_team_stats",
        rec(
            "team_stats",
            (
                load("nba_api/league_dash_team_stats_advanced.json"),
                load("nba_api/league_dash_team_stats_opponent_per100.json"),
            ),
        ),
    )

    def fetch_player_positions(_self: object, season: str) -> object:
        calls.append("positions")
        return load(
            "nba_api/player_index_2023-24.json"
            if season == "2023-24"
            else "nba_api/player_index.json"
        )

    monkeypatch.setattr(nba, "fetch_player_positions", fetch_player_positions)
    monkeypatch.setattr(
        EspnStatusProvider, "fetch_injuries", rec("espn", load("espn/injuries_mixed.json"))
    )
    return calls


def db_file(tmp_path: Path) -> Path:
    return tmp_path / "state" / "bot.sqlite3"


def test_ingest_force_stores_everything_readable_through_store(
    tmp_path: Path, clock: FixedClock, fetches: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """Ingest end to end: games, players, logs, team stats, fetch_log (feature 3 goal)."""
    assert cli.main(["ingest", "--force"]) == 0
    assert capsys.readouterr().err == ""
    assert sorted(fetches) == ["logs", "players", "schedule", "team_stats"]

    store = SqliteStore(db_file(tmp_path))
    try:
        sched = load("nba_api/schedule_league_v2.json")["leagueSchedule"]["gameDates"]
        every = [g for d in sched for g in d["games"] if g["gameId"].startswith("002")]
        assert len(every) == 100
        regular = [g for g in every if g["homeTeam"]["teamId"] and g["awayTeam"]["teamId"]]
        placeholders = [g for g in every if g not in regular]
        assert len(regular) == 99 and len(placeholders) == 1  # R19: placeholder dropped
        assert store.get_game(placeholders[0]["gameId"]) is None
        for g in (regular[0], regular[-1]):
            stored = store.get_game(g["gameId"])
            assert stored is not None
            assert stored.home_team_id == g["homeTeam"]["teamId"]
            assert stored.away_team_id == g["awayTeam"]["teamId"]
        # placeholder / non-regular-season games are not stored
        others = [g for d in sched for g in d["games"] if not g["gameId"].startswith("002")]
        assert others and all(store.get_game(g["gameId"]) is None for g in others)

        players = load("nba_api/common_all_players.json")["resultSets"][0]["rowSet"]
        p = store.get_player(players[0][0])
        assert p is not None and p.player_id == players[0][0]

        logs = load("nba_api/league_game_log_players.json")["resultSets"][0]
        h = logs["headers"]
        row = logs["rowSet"][0]
        log = store.get_game_log(row[h.index("GAME_ID")], row[h.index("PLAYER_ID")])
        assert log is not None
        assert (log.pts, log.reb, log.ast) == (
            row[h.index("PTS")],
            row[h.index("REB")],
            row[h.index("AST")],
        )
        assert log.minutes == row[h.index("MIN")]
        assert log.game_date == date.fromisoformat(row[h.index("GAME_DATE")])

        stats = store.team_stats_as_of(
            SEASON, nba_date(T0, load_config(ROOT / "config" / "bot.toml", {}).league_tz)
        )
        assert len(stats) == 30
        adv = load("nba_api/league_dash_team_stats_advanced.json")["resultSets"][0]
        first = adv["rowSet"][0]
        ah = adv["headers"]
        assert stats[first[ah.index("TEAM_ID")]].pace == first[ah.index("PACE")]

        for resource in ("schedule", "players", "game_logs", "team_stats"):
            assert store.last_fetched(f"{resource}:{SEASON}") == T0
    finally:
        store.close()


def test_second_ingest_within_24h_skips_and_forced_does_not(
    tmp_path: Path, clock: FixedClock, fetches: list[str]
) -> None:
    """Freshness guard (R23): second run within 24h makes no fetches; --force refetches."""
    assert cli.main(["ingest", "--force"]) == 0
    first_calls = len(fetches)
    assert first_calls == 4
    clock.advance(timedelta(hours=23, minutes=59))
    assert cli.main(["ingest"]) == 0
    assert len(fetches) == first_calls
    assert cli.main(["ingest", "--force"]) == 0
    assert len(fetches) == 2 * first_calls
    clock.advance(timedelta(hours=24, minutes=1))
    assert cli.main(["ingest"]) == 0
    assert len(fetches) == 3 * first_calls


def test_probe_save_dir_writes_eight_files_and_never_creates_db(
    tmp_path: Path, clock: FixedClock, fetches: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """Probe criterion: eight saved files, no store opened."""
    out = tmp_path / "saved"
    assert cli.main(["probe", "--save-dir", str(out)]) == 0
    written = sorted(str(p.relative_to(out)) for p in out.rglob("*") if p.is_file())
    assert written == [
        "espn/injuries.json",
        "nba_api/common_all_players.json",
        "nba_api/league_dash_team_stats_advanced.json",
        "nba_api/league_dash_team_stats_opponent_per100.json",
        "nba_api/league_game_log_players.json",
        "nba_api/player_index.json",
        "nba_api/player_index_2023-24.json",
        "nba_api/schedule_league_v2.json",
    ]
    assert json.loads((out / "espn/injuries.json").read_text()) == load("espn/injuries_mixed.json")
    assert json.loads((out / "nba_api/league_game_log_players.json").read_text()) == load(
        "nba_api/league_game_log_players.json"
    )
    assert len(capsys.readouterr().out.splitlines()) == 8
    assert list(db_file(tmp_path).parent.iterdir()) == []


def test_provider_failure_mid_ingest_exit_1_and_keeps_earlier_resources(
    tmp_path: Path,
    clock: FixedClock,
    fetches: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Failure rule (R23, 4.6): exit 1, one `provider error:` line, earlier resources kept."""

    def boom(*_a: object, **_k: object) -> object:
        raise ProviderError("nba_api: simulated outage\nsecond line")

    monkeypatch.setattr(NbaApiStatsProvider, "fetch_player_game_logs", boom)
    assert cli.main(["ingest", "--force"]) == 1
    err = capsys.readouterr().err.splitlines()
    assert len(err) == 1
    assert err[0].startswith("provider error: ") and "simulated outage" in err[0]

    store = SqliteStore(db_file(tmp_path))
    try:
        assert store.last_fetched(f"schedule:{SEASON}") == T0
        assert store.last_fetched(f"players:{SEASON}") == T0
        assert store.last_fetched(f"game_logs:{SEASON}") is None
        sched = load("nba_api/schedule_league_v2.json")["leagueSchedule"]["gameDates"]
        gid = next(g["gameId"] for d in sched for g in d["games"] if g["gameId"].startswith("002"))
        assert store.get_game(gid) is not None
        assert store.get_player(
            load("nba_api/common_all_players.json")["resultSets"][0]["rowSet"][0][0]
        )
    finally:
        store.close()


RUNNER = textwrap.dedent(
    """
    import json, socket, sys
    from datetime import UTC, datetime
    from pathlib import Path
    from nba_bot import cli
    from nba_bot.clock import FixedClock
    from nba_bot.providers.espn_status_provider import EspnStatusProvider
    from nba_bot.providers.nba_api_provider import NbaApiStatsProvider

    fix = Path(sys.argv[1])
    def load(rel):
        return json.loads((fix / rel).read_text())
    NbaApiStatsProvider.fetch_schedule = lambda self, s: load("nba_api/schedule_league_v2.json")
    NbaApiStatsProvider.fetch_players = lambda self, s: load("nba_api/common_all_players.json")
    NbaApiStatsProvider.fetch_player_game_logs = lambda self, s, t: load(
        "nba_api/league_game_log_players.json")
    NbaApiStatsProvider.fetch_team_stats = lambda self, s, t: (
        load("nba_api/league_dash_team_stats_advanced.json"),
        load("nba_api/league_dash_team_stats_opponent_per100.json"))
    EspnStatusProvider.fetch_injuries = lambda self: load("espn/injuries_mixed.json")
    NbaApiStatsProvider.fetch_player_positions = lambda self, s: load(
        "nba_api/player_index_2023-24.json" if s == "2023-24" else "nba_api/player_index.json")

    def blocked(*a, **k):
        raise RuntimeError("network access is blocked in tests")
    socket.socket.connect = blocked
    clock = FixedClock(datetime(2026, 11, 28, 15, 0, tzinfo=UTC))
    cli.SystemClock = lambda: clock
    sys.exit(cli.main(sys.argv[2:]))
    """
)


def test_ingest_in_a_subprocess_with_env_config_and_db(tmp_path: Path) -> None:
    """The process-level path: argv, env (BOT_DB_PATH), exit code, db file on disk."""
    runner = tmp_path / "runner.py"
    runner.write_text(RUNNER)
    db = tmp_path / "bot.sqlite3"
    env = {
        "PATH": "/usr/bin:/bin",
        "BOT_DB_PATH": str(db),
        "BOT_CONFIG_PATH": str(ROOT / "config" / "bot.toml"),
    }
    cmd = [sys.executable, "-I", str(runner), str(FIX)]
    done = subprocess.run(
        [*cmd, "ingest", "--force"],
        env=env,
        capture_output=True,
        text=True,
        cwd=tmp_path,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    assert db.exists()
    again = subprocess.run(
        [*cmd, "ingest"], env=env, capture_output=True, text=True, cwd=tmp_path, timeout=120
    )
    assert again.returncode == 0 and "skipped=True" in again.stdout
    store = SqliteStore(db)
    try:
        assert store.last_fetched(f"team_stats:{SEASON}") == T0
    finally:
        store.close()
    probe_db = tmp_path / "other.sqlite3"
    env["BOT_DB_PATH"] = str(probe_db)
    probed = subprocess.run(
        [*cmd, "probe", "--save-dir", str(tmp_path / "p")],
        env=env,
        capture_output=True,
        text=True,
        cwd=tmp_path,
        timeout=120,
    )
    assert probed.returncode == 0, probed.stderr
    assert len(list((tmp_path / "p").rglob("*.json"))) == 8
    assert not probe_db.exists()


def test_cli_usage_and_config_errors_end_to_end(
    clock: FixedClock,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R9 (no command: help on stderr, exit 2) and R12 (ConfigError: exit 2)."""
    assert cli.main([]) == 2
    assert capsys.readouterr().err != ""
    monkeypatch.setenv("BOT_CONFIG_PATH", str(tmp_path / "missing.toml"))
    assert cli.main(["ingest"]) == 2
    assert "config error:" in capsys.readouterr().err
    assert not db_file(tmp_path).exists()


def test_scaffold_and_core_entry_points_still_hold() -> None:
    """Earlier features: `python -m nba_bot --version` works and config/bot.toml loads."""
    done = subprocess.run(
        [sys.executable, "-I", "-m", "nba_bot", "--version"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=60,
    )
    assert done.returncode == 0
    from nba_bot import __version__

    assert done.stdout.strip() == __version__
    cfg = load_config(ROOT / "config" / "bot.toml", {})
    assert cfg.players and season_for(date(2026, 11, 29)) == SEASON


def test_ship_workflow_is_the_d15_comment_trigger() -> None:
    """D15 structure: issue_comment only, no checkout, no label trigger, owner+PR guard."""
    wf = load_workflow(ROOT / ".github" / "workflows" / "ship.yml")
    triggers = workflow_triggers(wf)
    assert set(triggers) == {"issue_comment"}
    assert triggers["issue_comment"] == {"types": ["created"]}
    job = wf["jobs"]["ship"]
    steps = job["steps"]
    assert all("uses" not in s for s in steps), "ship.yml must not check out or use actions"
    condition = job["if"]
    assert "github.event.issue.pull_request" in condition
    assert "github.repository_owner" in condition
    assert "github.event.comment.user.login" in condition
    perms = wf["permissions"]
    assert perms["contents"] == "write" and perms["pull-requests"] == "write"
    env = steps[0]["env"]
    # the comment body reaches the script only through env, never interpolated into the shell
    assert "github.event.comment.body" not in steps[0]["run"]
    assert "COMMENT_BODY" in env
    # the script parses as bash-ish text that calls merge with the head-sha pin
    assert "--match-head-commit" in steps[0]["run"]


def test_github_settings_describes_approved_not_label() -> None:
    """D15 doc: the ship label is to be deleted and /approved is the human gate."""
    text = (ROOT / "docs" / "ops" / "github-settings.md").read_text(encoding="utf-8")
    headings = [ln for ln in text.splitlines() if ln.startswith("## ")]
    assert any("Delete the `ship` label" in h for h in headings)
    spans = text.count("`/approved`")
    assert spans >= 3
    assert "Add the `ship` label" not in text


def test_all_python_modules_parse_and_package_is_importable() -> None:
    """The pieces fit: every module in nba_bot parses and the layers import in order."""
    for path in (ROOT / "nba_bot").rglob("*.py"):
        ast.parse(path.read_text(encoding="utf-8"))
    done = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import nba_bot.cli, nba_bot.jobs.ingest, nba_bot.providers.base",
        ],
        capture_output=True,
        text=True,
        cwd="/",
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
