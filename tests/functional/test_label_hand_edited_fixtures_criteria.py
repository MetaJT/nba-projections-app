"""Validator tests for ticket test-cleanup/01 (label the hand-edited fixture values).

Each test names the acceptance criterion it checks. Saved fixtures only; no network and no
git history. The pre-ticket content of each fixture is pinned two ways, because CI must not
depend on git: a SHA-256 of the canonical JSON of the pre-ticket object (taken from
origin/main before this ticket, "meta" removed), and, for the ESPN parse results, the exact
expected values computed from the pre-ticket copies.
"""

from __future__ import annotations

import hashlib
import json
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from nba_bot.config import TrackedPlayer
from nba_bot.domain import PlayerStatus, StatusLevel
from nba_bot.providers.espn_status_provider import parse_injuries

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures"
NOW = datetime(2026, 11, 28, 18, 0, tzinfo=UTC)

# Canonical-JSON SHA-256 of each pre-ticket fixture with "meta" removed (from origin/main).
PRE_TICKET_SHA256 = {
    "nba_api/schedule_league_v2.json": (
        "7018b646c4257b0fd1bb7f46cda542ef0bdf800726615122c9310a166696e26e"
    ),
    "espn/injuries_mixed.json": "67c6b7ae409ace9994723974c66527be27cdec9c30e1ead9993a20d1e7b383ad",
    "espn/injuries_empty.json": "1d4fb322a602b97d5e03707cbb56eb3e80747ede84934561b53c1e27e8e12223",
}
# Raw-byte SHA-256 of the fixtures this ticket must not touch (from origin/main).
UNTOUCHED_SHA256 = {
    "nba_api/common_all_players.json": (
        "c78f2695d22fdd32226dcf7637279493996ea538d543e1f85cd15ce3fd74ad52"
    ),
    "nba_api/league_dash_team_stats_advanced.json": (
        "11dc0ebea68b83bf6375261ac8c257a67fc573c934869f80296f4eae9a2c1eec"
    ),
    "nba_api/league_dash_team_stats_opponent_per100.json": (
        "7055fe48f4fea042f47c564bcdf44dc49d052949624a3b7129517eeb03f26184"
    ),
    "nba_api/league_game_log_players.json": (
        "004b5e3e2c4288347c36b71df527e53275d151371109e395d87ef096903a78db"
    ),
}

# Pre-ticket parse results for the six tracked players: (level, detail) by player id.
A = StatusLevel.AVAILABLE
EXPECTED_MIXED: dict[int, tuple[StatusLevel, str | None]] = {
    1629029: (StatusLevel.OUT, "Left hamstring strain"),
    1641705: (A, None),
    1628369: (StatusLevel.QUESTIONABLE, "Left ankle sprain"),
    203507: (StatusLevel.QUESTIONABLE, "Right knee soreness"),
    1628983: (StatusLevel.DOUBTFUL, "Hip soreness"),
    203999: (A, None),
}
EXPECTED_EMPTY: dict[int, tuple[StatusLevel, str | None]] = {
    pid: (A, None) for pid in (1629029, 1641705, 1628369, 203507, 1628983, 203999)
}


def _load(rel: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / rel).read_text(encoding="utf-8"))
    return data


def _without_meta(raw: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in raw.items() if k != "meta"}


def _canonical_sha(obj: Any) -> str:  # noqa: ANN401
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode()).hexdigest()


def _players() -> list[TrackedPlayer]:
    raw = tomllib.loads((ROOT / "config" / "bot.toml").read_text(encoding="utf-8"))
    return [
        TrackedPlayer(id=p["id"], name=p["name"], status_names=tuple(p["status_names"]))
        for p in raw["players"]
    ]


def _note(rel: str) -> str:
    meta = _load(rel)["meta"]
    assert set(meta) == {"note"}
    note = meta["note"]
    assert isinstance(note, str)
    return note


# ---- criterion 1: schedule note ----------------------------------------------------------


def test_c1_schedule_note_labels_the_postponed_game_edit() -> None:
    note = _note("nba_api/schedule_league_v2.json")
    for token in ("0022600327", "postponedStatus", '"P"', '"N"', "gameStatusText", '"PPD"'):
        assert token in note, token
    assert "captured gameStatusText was not recorded" in note
    assert "no game in the live capture was postponed" in note
    assert "unconfirmed against the live source" in note


def test_c1_schedule_note_keeps_source_capture_trim_and_cup_placeholders() -> None:
    note = _note("nba_api/schedule_league_v2.json")
    for token in ("ScheduleLeagueV2", "2026-11-29", "2026-11-20..2026-12-03", "Cup"):
        assert token in note, token


# ---- criterion 2: schedule values unchanged ----------------------------------------------


def test_c2_schedule_equals_its_pre_ticket_copy_without_meta() -> None:
    rel = "nba_api/schedule_league_v2.json"
    assert _canonical_sha(_without_meta(_load(rel))) == PRE_TICKET_SHA256[rel]


# ---- criterion 3: injuries_mixed note ----------------------------------------------------


def test_c3_mixed_meta_has_only_a_note_naming_every_hand_written_entry() -> None:
    raw = _load("espn/injuries_mixed.json")
    assert isinstance(raw["meta"], dict)
    assert set(raw["meta"]) == {"note"}
    note = _note("espn/injuries_mixed.json")
    for token in (
        "Luka Doncic",
        "Giannis Antetokounmpo",
        "Jayson Tatum",
        "Shai Gilgeous-Alexander",
        "Questionable",
        "Doubtful",
        "Not Specified",
        "Mitchell Robinson",
        "2026-11-28",
    ):
        assert token in note, token
    assert "the Questionable and Doubtful texts were never seen live and are unconfirmed" in note


def test_c3_mixed_note_gives_team_and_status_for_each_hand_written_entry() -> None:
    note = _note("espn/injuries_mixed.json")
    for entry in (
        "Luka Doncic, Out (Dallas Mavericks)",
        "Giannis Antetokounmpo, Questionable (Milwaukee Bucks)",
        "Jayson Tatum, Day-To-Day (Boston Celtics)",
        "Shai Gilgeous-Alexander, Doubtful (Oklahoma City Thunder",
    ):
        assert entry in note, entry
    assert "none of the six tracked players was on ESPN's list at capture time" in note


# ---- criterion 4: injuries_empty note ----------------------------------------------------


def test_c4_empty_meta_has_only_a_note_saying_no_value_was_edited_by_hand() -> None:
    raw = _load("espn/injuries_empty.json")
    assert isinstance(raw["meta"], dict)
    assert set(raw["meta"]) == {"note"}
    note = _note("espn/injuries_empty.json")
    assert "No value in it was edited by hand" in note
    assert "same capture as injuries_mixed.json" in note


# ---- criterion 5: ESPN values unchanged --------------------------------------------------


@pytest.mark.parametrize("rel", ["espn/injuries_mixed.json", "espn/injuries_empty.json"])
def test_c5_espn_fixture_equals_its_pre_ticket_copy_without_meta(rel: str) -> None:
    raw = _load(rel)
    assert "meta" in raw
    assert _canonical_sha(_without_meta(raw)) == PRE_TICKET_SHA256[rel]


# ---- criterion 6: parse results unchanged ------------------------------------------------


@pytest.mark.parametrize(
    ("rel", "expected"),
    [
        ("espn/injuries_mixed.json", EXPECTED_MIXED),
        ("espn/injuries_empty.json", EXPECTED_EMPTY),
    ],
    ids=["mixed", "empty"],
)
def test_c6_parse_results_for_the_six_players_match_the_pre_ticket_results(
    rel: str, expected: dict[int, tuple[StatusLevel, str | None]]
) -> None:
    players = _players()
    assert {p.id for p in players} == set(expected)
    result = parse_injuries(_load(rel), players, NOW)
    want = {
        pid: PlayerStatus(player_id=pid, level=level, detail=detail, source="espn", fetched_at=NOW)
        for pid, (level, detail) in expected.items()
    }
    assert result == want


# ---- criterion 7: only the three fixtures changed ----------------------------------------


def test_c7_the_other_fixtures_are_byte_identical_and_no_fixture_was_added() -> None:
    on_disk = {p.relative_to(FIXTURES).as_posix() for p in FIXTURES.rglob("*") if p.is_file()}
    assert on_disk == {".gitkeep", *PRE_TICKET_SHA256, *UNTOUCHED_SHA256}
    for rel, digest in UNTOUCHED_SHA256.items():
        assert hashlib.sha256((FIXTURES / rel).read_bytes()).hexdigest() == digest, rel
