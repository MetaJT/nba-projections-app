"""Validator tests for ticket projection-data/05 (backfill config, probe position steps).

Each test names the acceptance criterion it checks. Every fetch is replaced with a saved
fixture; nothing touches the network, the store, or Discord.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import re
import tomllib
import typing
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from conftest import markdown_section

import nba_bot.cli as cli_mod
from nba_bot.clock import FixedClock
from nba_bot.config import BotConfig, ConfigError, load_config
from nba_bot.providers.base import ProviderError
from nba_bot.providers.espn_status_provider import EspnStatusProvider
from nba_bot.providers.nba_api_provider import NbaApiStatsProvider, parse_position

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures"
CONFIG = ROOT / "config" / "bot.toml"
NOW = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
ENV_SENTINEL = "https://discord.example/api/webhooks/SENTINEL-SECRET-456"
STEP_PREFIXES = [
    "get_season_schedule:",
    "get_teams:",
    "get_players:",
    "get_player_game_logs:",
    "get_team_stats:",
    "get_player_positions(2026-27):",
    "get_player_positions(2023-24):",
    "get_statuses:",
]
SIX_FILES = {
    "espn/injuries.json",
    "nba_api/schedule_league_v2.json",
    "nba_api/common_all_players.json",
    "nba_api/league_game_log_players.json",
    "nba_api/league_dash_team_stats_advanced.json",
    "nba_api/league_dash_team_stats_opponent_per100.json",
}
PLAYER_FIELDS = "player_id, position_raw, groups, season"


def load(rel: str) -> Any:  # noqa: ANN401
    return json.loads((FIX / rel).read_text(encoding="utf-8"))


def toml_copy(tmp_path: Path, transform: Callable[[str], str], changes: bool = True) -> Path:
    text = CONFIG.read_text(encoding="utf-8")
    new = transform(text)
    assert (new != text) == changes
    path = tmp_path / "bot.toml"
    path.write_text(new, encoding="utf-8")
    return path


def with_past_seasons(tmp_path: Path, literal: str) -> Path:
    return toml_copy(
        tmp_path,
        lambda t: re.sub(r"^past_seasons = 3", f"past_seasons = {literal}", t, flags=re.M),
        changes=literal != "3",
    )


# ---- Config (criteria 1 to 5) ----------------------------------------------------------


def test_c1_committed_config_has_backfill_3_with_comments() -> None:
    """Criterion 1: backfill_past_seasons == 3 (an int), exact table, exact comments."""
    config = load_config(CONFIG, {})
    assert config.backfill_past_seasons == 3
    assert type(config.backfill_past_seasons) is int
    text = CONFIG.read_text(encoding="utf-8")
    assert tomllib.loads(text)["backfill"] == {"past_seasons": 3}
    header = next(ln for ln in text.splitlines() if ln.startswith("[backfill]"))
    key = next(ln for ln in text.splitlines() if ln.startswith("past_seasons = 3"))
    assert header.split("#", 1)[1].strip() == "D26"
    assert key.split("#", 1)[1].strip() == "seasons before the current one (Jordan, 2026-12-02)"
    assert header.split("#", 1)[0].strip() == "[backfill]"
    assert key.split("#", 1)[0].strip() == "past_seasons = 3"
    lines = text.splitlines()
    order = [next(i for i, ln in enumerate(lines) if ln.startswith(h)) for h in
             ("[model]", "[backfill]", "[baseline]")]  # fmt: skip
    assert order == sorted(order)


def test_c2_missing_backfill_table_message_is_exact(tmp_path: Path) -> None:
    """Criterion 2: no [backfill] table gives exactly 'missing config key: backfill'."""
    path = toml_copy(
        tmp_path,
        lambda t: re.sub(r"^\[backfill\].*\npast_seasons = 3.*\n\n", "", t, flags=re.M),
    )
    assert "[backfill]" not in path.read_text(encoding="utf-8")
    with pytest.raises(ConfigError) as info:
        load_config(path, {})
    assert str(info.value) == "missing config key: backfill"


def test_c2_missing_past_seasons_key_message_is_exact(tmp_path: Path) -> None:
    """Criterion 2: [backfill] without past_seasons gives the exact dotted-key message."""
    path = toml_copy(tmp_path, lambda t: re.sub(r"^past_seasons = 3.*\n", "", t, flags=re.M))
    assert "[backfill]" in path.read_text(encoding="utf-8")
    with pytest.raises(ConfigError) as info:
        load_config(path, {})
    assert str(info.value) == "missing config key: backfill.past_seasons"


@pytest.mark.parametrize("value", [0, 1, 2, 3])
def test_c3_past_seasons_0_to_3_are_loaded(tmp_path: Path, value: int) -> None:
    """Criterion 3: each value from 0 to 3 is loaded as that int."""
    config = load_config(with_past_seasons(tmp_path, str(value)), {})
    assert config.backfill_past_seasons == value
    assert type(config.backfill_past_seasons) is int


@pytest.mark.parametrize("literal", ["-1", "4", "true", "2.0", '"3"'])
def test_c4_bad_past_seasons_raise_config_error_naming_the_key(
    tmp_path: Path, literal: str
) -> None:
    """Criterion 4: -1, 4, true, 2.0 and "3" raise ConfigError naming backfill.past_seasons."""
    path = with_past_seasons(tmp_path, literal)
    env = {"DISCORD_WEBHOOK_URL": ENV_SENTINEL, "BOT_STATE_BRANCH": "branch-SENTINEL-XYZ"}
    with pytest.raises(ConfigError) as info:
        load_config(path, env)
    assert "backfill.past_seasons" in str(info.value)
    assert ENV_SENTINEL not in str(info.value)
    assert "SENTINEL" not in str(info.value)


def test_c5_botconfig_fields_order_type_and_repr() -> None:
    """Criterion 5: eleven existing fields in order, then backfill_past_seasons: int."""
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
    assert typing.get_type_hints(BotConfig)["backfill_past_seasons"] is int
    assert [f.name for f in fields if not f.repr] == ["discord_webhook_url"]


# ---- Probe (criteria 6 to 15) ----------------------------------------------------------


Positions = list[str]


@pytest.fixture
def probe(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Positions:
    """Fake every fetch; the returned list records each fetch_player_positions season."""
    for name in ("BOT_CONFIG_PATH", "BOT_DB_PATH", "BOT_STATE_BRANCH", "DISCORD_WEBHOOK_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(ROOT)
    seasons: Positions = []
    nba = NbaApiStatsProvider
    for attr, rel in [
        ("fetch_schedule", "nba_api/schedule_league_v2.json"),
        ("fetch_players", "nba_api/common_all_players.json"),
        ("fetch_player_game_logs", "nba_api/league_game_log_players.json"),
    ]:
        monkeypatch.setattr(nba, attr, lambda self, *a, rel=rel: load(rel))
    pair = (
        load("nba_api/league_dash_team_stats_advanced.json"),
        load("nba_api/league_dash_team_stats_opponent_per100.json"),
    )
    monkeypatch.setattr(nba, "fetch_team_stats", lambda self, *a: pair)
    monkeypatch.setattr(
        EspnStatusProvider, "fetch_injuries", lambda self: load("espn/injuries_mixed.json")
    )

    def positions(self: object, season: str) -> Any:  # noqa: ANN401
        seasons.append(season)
        return load(
            "nba_api/player_index_2023-24.json"
            if season == "2023-24"
            else "nba_api/player_index.json"
        )

    monkeypatch.setattr(nba, "fetch_player_positions", positions)
    clock = FixedClock(NOW)
    monkeypatch.setattr(cli_mod, "SystemClock", lambda: clock)
    return seasons


def run_probe(capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, list[str], list[str]]:
    code = cli_mod.main(["probe", *args])
    got = capsys.readouterr()
    return code, got.out.splitlines(), got.err.splitlines()


def hand_line(season: str, raw: dict[str, Any]) -> str:
    """Build the position line by hand from a raw PlayerIndex response (Scope item 3)."""
    result_set = next(r for r in raw["resultSets"] if r["name"] == "PlayerIndex")
    col = result_set["headers"].index("POSITION")
    values = [row[col] for row in result_set["rowSet"]]
    counts: dict[str, int] = {}
    for value in values:
        written = json.dumps(value)
        counts[written] = counts.get(written, 0) + 1
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    unparsed = sum(1 for v in values if v is None or parse_position(v) == ())
    from nba_bot.providers.nba_api_provider import parse_player_positions

    rows = len(parse_player_positions(raw, season))
    listed = ", ".join(f"{t}={n}" for t, n in ordered)
    return (
        f"get_player_positions({season}): {rows} rows; fields: {PLAYER_FIELDS}; "
        f"positions: {listed}; unparsed: {unparsed}"
    )


def test_c6_eight_lines_in_order(probe: Positions, capsys: pytest.CaptureFixture[str]) -> None:
    """Criterion 6: returns 0 and prints exactly eight lines in the stated order."""
    code, out, err = run_probe(capsys)
    assert code == 0
    assert err == []
    assert len(out) == 8
    for line, prefix in zip(out, STEP_PREFIXES, strict=True):
        assert line.startswith(prefix), (line, prefix)


def test_c7_positions_fetched_twice_current_then_oldest(
    probe: Positions, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 7: fetch_player_positions called with "2026-27" then "2023-24"."""
    assert run_probe(capsys)[0] == 0
    assert probe == ["2026-27", "2023-24"]


def test_c7_past_seasons_1_asks_for_2025_26(
    probe: Positions,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Criterion 7: with past_seasons = 1 the second call is for "2025-26"."""
    monkeypatch.setenv("BOT_CONFIG_PATH", str(with_past_seasons(tmp_path, "1")))
    code, out, _ = run_probe(capsys)
    assert code == 0
    assert probe == ["2026-27", "2025-26"]
    assert out[6].startswith("get_player_positions(2025-26):")


def test_c8_current_season_line_matches_hand_built_line(
    probe: Positions, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 8: the 2026-27 line equals the hand-built line, character for character."""
    _, out, _ = run_probe(capsys)
    assert out[5] == hand_line("2026-27", load("nba_api/player_index.json"))
    assert out[6] == hand_line("2023-24", load("nba_api/player_index_2023-24.json"))
    # Pinned independently of the helper: ordering rule and null/"" spelling.
    assert (
        '; positions: "C"=36, "F"=36, "F-C"=36, "G"=36, "G-F"=36, "C-F"=35, "Center"=35, '
        '"Forward"=35, "Guard-Forward"=35, ""=1, null=1; unparsed: 2'
    ) in out[5]


def test_c9_distinct_texts_counts_order_and_unparsed(
    probe: Positions, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 9: F-C, F-C, G, "" and null give the exact tail and 3 rows."""
    raw = copy.deepcopy(load("nba_api/player_index.json"))
    result_set = next(r for r in raw["resultSets"] if r["name"] == "PlayerIndex")
    col = result_set["headers"].index("POSITION")
    result_set["rowSet"] = result_set["rowSet"][:5]
    for row, value in zip(result_set["rowSet"], ["F-C", "F-C", "G", "", None], strict=True):
        row[col] = value
    monkeypatch.setattr(NbaApiStatsProvider, "fetch_player_positions", lambda self, s: raw)
    code, out, _ = run_probe(capsys)
    assert code == 0
    assert out[5] == (
        f"get_player_positions(2026-27): 3 rows; fields: {PLAYER_FIELDS}; "
        'positions: "F-C"=2, ""=1, "G"=1, null=1; unparsed: 2'
    )


def test_c10_save_dir_writes_eight_files_equal_to_the_fake(
    probe: Positions, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """Criterion 10: six existing files plus the two player_index files, each equal to the fake."""
    out_dir = tmp_path / "out"
    assert run_probe(capsys, "--save-dir", str(out_dir))[0] == 0
    files = {p.relative_to(out_dir).as_posix() for p in out_dir.rglob("*") if p.is_file()}
    assert files == SIX_FILES | {"nba_api/player_index.json", "nba_api/player_index_2023-24.json"}
    assert json.loads((out_dir / "nba_api/player_index.json").read_text()) == load(
        "nba_api/player_index.json"
    )
    assert json.loads((out_dir / "nba_api/player_index_2023-24.json").read_text()) == load(
        "nba_api/player_index_2023-24.json"
    )


def test_c11_oldest_season_failure_is_reported_and_probe_continues(
    probe: Positions, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 11: ProviderError for 2023-24 only: exit 1, one stderr line, seven stdout."""

    def positions(self: object, season: str) -> Any:  # noqa: ANN401
        if season == "2023-24":
            raise ProviderError("blocked")
        return load("nba_api/player_index.json")

    monkeypatch.setattr(NbaApiStatsProvider, "fetch_player_positions", positions)
    code, out, err = run_probe(capsys)
    assert code == 1
    assert err == ["probe failed: get_player_positions(2023-24): blocked"]
    assert len(out) == 7
    expected = [p for p in STEP_PREFIXES if p != "get_player_positions(2023-24):"]
    for line, prefix in zip(out, expected, strict=True):
        assert line.startswith(prefix), (line, prefix)
    assert out[-1].startswith("get_statuses:")


def test_c12_past_seasons_0_skips_the_oldest_step(
    probe: Positions,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Criterion 12: past_seasons = 0: seven lines, one fetch, no error, seven files."""
    monkeypatch.setenv("BOT_CONFIG_PATH", str(with_past_seasons(tmp_path, "0")))
    out_dir = tmp_path / "out"
    code, out, err = run_probe(capsys, "--save-dir", str(out_dir))
    assert code == 0
    assert err == []
    expected = [p for p in STEP_PREFIXES if p != "get_player_positions(2023-24):"]
    assert len(out) == 7
    for line, prefix in zip(out, expected, strict=True):
        assert line.startswith(prefix), (line, prefix)
    assert [ln for ln in out if ln.startswith("get_player_positions(")] == [
        hand_line("2026-27", load("nba_api/player_index.json"))
    ]
    assert probe == ["2026-27"]
    files = {p.relative_to(out_dir).as_posix() for p in out_dir.rglob("*") if p.is_file()}
    assert files == SIX_FILES | {"nba_api/player_index.json"}
    assert not [f for f in files if re.fullmatch(r"nba_api/player_index_.+\.json", f)]


def test_c13_parse_failure_names_the_exception_type_for_both_seasons(
    probe: Positions, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 13: a KeyError from parse_player_positions gives two probe failed lines."""

    def boom(*args: object, **kwargs: object) -> object:
        raise KeyError("PlayerIndex")

    monkeypatch.setattr(cli_mod, "parse_player_positions", boom)
    code, out, err = run_probe(capsys)
    assert code == 1
    assert err == [
        "probe failed: get_player_positions(2026-27): KeyError: 'PlayerIndex'",
        "probe failed: get_player_positions(2023-24): KeyError: 'PlayerIndex'",
    ]
    assert out[-1].startswith("get_statuses:")


def test_c14_probe_opens_no_store_even_with_a_missing_db_directory(
    probe: Positions,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Criterion 14: BOT_DB_PATH into a missing directory: exit 0, directory still missing."""
    missing = tmp_path / "no-such-dir"
    monkeypatch.setenv("BOT_DB_PATH", str(missing / "bot.sqlite3"))
    code, _, err = run_probe(capsys)
    assert code == 0
    assert err == []
    assert not missing.exists()


def test_c15_readme_probe_section_mentions_position_texts_and_oldest_season() -> None:
    """Criterion 15: the README's Probe section mentions position texts and the oldest season."""
    section = " ".join(
        markdown_section((ROOT / "README.md").read_text(encoding="utf-8"), "Probe").split()
    )
    assert "`position` texts" in section
    assert "oldest backfill season" in section


# ---- Existing validator tests that run the probe (criteria 16 to 22) ------------------


def test_c22_every_test_file_that_runs_the_probe_fakes_fetch_player_positions() -> None:
    """Criterion 22: each file under tests/ that runs the probe also fakes the positions fetch."""
    runs_probe = re.compile(r'main\(\s*\[\s*"probe"|\[\*cmd,\s*"probe"|"probe",\s*"--save-dir"')
    found = []
    for path in sorted((ROOT / "tests").rglob("*.py")):
        if path == Path(__file__):
            continue
        text = path.read_text(encoding="utf-8")
        if runs_probe.search(text):
            found.append(path.relative_to(ROOT).as_posix())
            assert "fetch_player_positions" in text, path
    assert found == [
        "tests/e2e/test_data_providers_feature.py",
        "tests/functional/test_cleanup_spacing_probe_errors_criteria.py",
        "tests/functional/test_cli_probe_criteria.py",
        "tests/functional/test_ingest_criteria.py",
        "tests/unit/test_cli_probe.py",
    ]


def test_c21_runner_fakes_positions_and_blocks_sockets_before_main() -> None:
    """Criterion 21: RUNNER sets the fake and replaces socket.socket.connect before cli.main."""
    text = (ROOT / "tests" / "e2e" / "test_data_providers_feature.py").read_text(encoding="utf-8")
    start = text.index("RUNNER = textwrap.dedent(")
    RUNNER = text[start : text.index("\n)\n", start)]
    assert RUNNER.index("NbaApiStatsProvider.fetch_player_positions =") < RUNNER.index("cli.main")
    assert RUNNER.index("socket.socket.connect = ") < RUNNER.index("cli.main")
