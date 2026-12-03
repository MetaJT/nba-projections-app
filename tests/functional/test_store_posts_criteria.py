"""Validator tests for ticket core/09 (store posts: claims, sent and failed marks, stale claims).

Each test names the acceptance criterion it checks. The database is a real SQLite file under
tmp_path; stored text is read through a separate sqlite3 connection.

Store-test rules: never assert an exact count of Store members (only ticket 10 checks the final
set); build an "old" database only by applying MIGRATIONS[:n] to a fresh file.
"""

from __future__ import annotations

import dataclasses
import inspect
import json
import re
import sqlite3
import subprocess
import sys
import threading
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, get_type_hints

import pytest

from nba_bot.domain import (
    GameStatus,
    PostKind,
    PostStatus,
    Projection,
    ScheduledGame,
    StatLine,
)
from nba_bot.storage.base import PostRecord, Store, StoreConflictError
from nba_bot.storage.migrations import MIGRATIONS
from nba_bot.storage.sqlite_store import SqliteStore

ROOT = Path(__file__).resolve().parents[2]
T = datetime(2026, 11, 27, 23, 35, tzinfo=UTC)
LATER = datetime(2026, 11, 27, 23, 36, tzinfo=UTC)
GID = "0022600301"
KEY = "pregame:0022600301:203999"

# (name, type, notnull, pk) per section 3.2
POST_COLUMNS = [
    ("post_key", "TEXT", 0, 1),
    ("kind", "TEXT", 1, 0),
    ("game_id", "TEXT", 0, 0),
    ("player_id", "INTEGER", 0, 0),
    ("eval_date", "TEXT", 0, 0),
    ("projection_id", "INTEGER", 0, 0),
    ("content", "TEXT", 1, 0),
    ("status", "TEXT", 1, 0),
    ("run_id", "TEXT", 1, 0),
    ("claimed_at", "TEXT", 1, 0),
    ("sent_at", "TEXT", 0, 0),
    ("failed_at", "TEXT", 0, 0),
    ("discord_message_id", "TEXT", 0, 0),
    ("error", "TEXT", 0, 0),
]


def _query(path: Path, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _rows(path: Path) -> list[tuple[Any, ...]]:
    return _query(path, "SELECT * FROM posts ORDER BY post_key")


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return tmp_path / "bot.db"


@pytest.fixture
def store(db: Path) -> Iterator[SqliteStore]:
    s = SqliteStore(db)
    yield s
    s.close()


def pre(key: str = KEY, run: str = "100-1", at: datetime = T, **kw: Any) -> PostRecord:  # noqa: ANN401
    fields: dict[str, Any] = {
        "post_key": key,
        "kind": PostKind.PREGAME,
        "content": "text",
        "status": PostStatus.CLAIMED,
        "run_id": run,
        "claimed_at": at,
        "game_id": GID,
        "player_id": 203999,
        "projection_id": 1,
    }
    fields.update(kw)
    return PostRecord(**fields)


def _make_status(store: SqliteStore, key: str, status: str) -> None:
    """Drive a post into the given final status through the public API."""
    assert store.claim_post(pre(key))
    if status == "sent":
        store.mark_sent(key, "mid-1", LATER)
    elif status == "failed":
        store.mark_failed(key, "HTTP 500", LATER)
    elif status == "abandoned":
        assert store.abandon_stale_claims("other-run") >= 1


# ---- criterion 1 ----


def test_criterion_1_posts_table_columns_and_pk(db: Path) -> None:
    SqliteStore(db).close()
    info = _query(db, "PRAGMA table_info(posts)")
    assert [(r[1], r[2], r[3], r[5]) for r in info] == POST_COLUMNS


def test_criterion_1_index_on_run_id_status(db: Path) -> None:
    SqliteStore(db).close()
    found = []
    for r in _query(db, "PRAGMA index_list(posts)"):
        if r[1].startswith("sqlite_autoindex_"):
            continue
        found.append([c[2] for c in _query(db, f"PRAGMA index_info({r[1]})")])
    assert found == [["run_id", "status"]]


def test_criterion_1_in_memory_store_has_posts() -> None:
    s = SqliteStore(":memory:")
    names = {r[0] for r in s._conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "posts" in names
    cols = [r[1] for r in s._conn.execute("PRAGMA table_info(posts)")]
    assert cols == [c[0] for c in POST_COLUMNS]
    s.close()


# ---- criterion 2 ----


def test_criterion_2_migration_5_applies_to_v4_db_with_data(db: Path) -> None:
    assert len(MIGRATIONS) >= 5
    conn = sqlite3.connect(db)
    for migration in MIGRATIONS[:4]:
        conn.executescript(migration)
    conn.execute("PRAGMA user_version = 4")
    conn.execute(
        "INSERT INTO projections (projection_id, game_id, player_id, model_name, model_version,"
        " pts, reb, ast, expected_minutes, details_json, created_at)"
        " VALUES (7, ?, 203999, 'baseline', '1.0.0', 27.4, 12.1, 9.3, 35.2, ?, ?)",
        (GID, json.dumps({"k": 1.0}), "2026-11-27T20:00:00+00:00"),
    )
    conn.commit()
    conn.close()
    assert _query(db, "PRAGMA user_version") == [(4,)]
    s = SqliteStore(db)
    got = s.get_projection(7)
    assert got is not None
    assert got.projection == Projection(
        203999, GID, "baseline", "1.0.0", StatLine(27.4, 12.1, 9.3), 35.2, {"k": 1.0}
    )
    assert s.claim_post(pre()) is True
    s.close()
    assert _query(db, "PRAGMA user_version") == [(len(MIGRATIONS),)]
    assert _query(db, "SELECT count(*) FROM projections") == [(1,)]


# ---- criterion 3 ----


def test_criterion_3_post_record_fields_order_defaults_frozen() -> None:
    fs = dataclasses.fields(PostRecord)
    assert [f.name for f in fs] == [
        "post_key",
        "kind",
        "content",
        "status",
        "run_id",
        "claimed_at",
        "game_id",
        "player_id",
        "eval_date",
        "projection_id",
        "sent_at",
        "failed_at",
        "discord_message_id",
        "error",
    ]
    for f in fs[6:]:
        assert f.default is None, f.name
    for f in fs[:6]:
        assert f.default is dataclasses.MISSING, f.name
    with pytest.raises(dataclasses.FrozenInstanceError):
        pre().content = "x"  # type: ignore[misc]


# ---- criterion 4 ----


def test_criterion_4_claim_pregame_roundtrip_and_stored_text(store: SqliteStore, db: Path) -> None:
    r = pre()
    assert store.claim_post(r) is True
    got = store.get_post(KEY)
    assert got == r
    assert got is not None
    assert isinstance(got.kind, PostKind)
    assert isinstance(got.status, PostStatus)
    assert got.claimed_at.utcoffset() == timedelta(0)
    assert _query(db, "SELECT claimed_at FROM posts WHERE post_key = ?", (KEY,)) == [
        ("2026-11-27T23:35:00+00:00",)
    ]


def test_criterion_4_non_utc_claimed_at_is_stored_as_utc(store: SqliteStore, db: Path) -> None:
    from zoneinfo import ZoneInfo

    r = pre(at=datetime(2026, 11, 27, 18, 35, tzinfo=ZoneInfo("America/New_York")))
    assert store.claim_post(r)
    assert _query(db, "SELECT claimed_at FROM posts") == [("2026-11-27T23:35:00+00:00",)]
    got = store.get_post(KEY)
    assert got is not None
    assert got.claimed_at == r.claimed_at
    assert got.claimed_at.utcoffset() == timedelta(0)


# ---- criterion 5 ----


def test_criterion_5_eval_post_roundtrip(store: SqliteStore, db: Path) -> None:
    r = PostRecord(
        post_key="eval:2026-11-27",
        kind=PostKind.EVAL,
        content="eval",
        status=PostStatus.CLAIMED,
        run_id="100-1",
        claimed_at=T,
        eval_date=date(2026, 11, 27),
    )
    assert store.claim_post(r) is True
    got = store.get_post(r.post_key)
    assert got == r
    assert got is not None
    assert got.eval_date == date(2026, 11, 27)
    assert _query(db, "SELECT eval_date, game_id, player_id, projection_id FROM posts") == [
        ("2026-11-27", None, None, None)
    ]


# ---- criterion 6 ----


def test_criterion_6_second_claim_same_key_returns_false_row_unchanged(
    store: SqliteStore, db: Path
) -> None:
    r = pre()
    assert store.claim_post(r)
    before = _rows(db)
    other = pre(content="different", run="200-1", at=T + timedelta(hours=1))
    assert store.claim_post(other) is False
    assert store.get_post(KEY) == r
    assert _rows(db) == before


# ---- criterion 7 (and adversarial: every status) ----


@pytest.mark.parametrize("final", ["claimed", "sent", "failed", "abandoned"])
def test_criterion_7_claim_existing_key_in_every_status_is_false_and_byte_identical(
    store: SqliteStore, db: Path, final: str
) -> None:
    _make_status(store, KEY, final)
    before = _rows(db)
    assert store.get_post(KEY) is not None
    assert store.get_post(KEY).status.value == final  # type: ignore[union-attr]
    again = pre(content="new", run="999-9", at=T + timedelta(days=1))
    assert store.claim_post(again) is False
    assert _rows(db) == before


def test_criterion_7_same_record_claimed_twice_second_is_false(store: SqliteStore) -> None:
    r = pre()
    assert store.claim_post(r) is True
    assert store.claim_post(r) is False
    assert store.claim_post(r) is False


# ---- criterion 8 ----


@pytest.mark.parametrize(
    "bad",
    [
        {"status": PostStatus.SENT},
        {"status": PostStatus.FAILED},
        {"status": PostStatus.ABANDONED},
        {"sent_at": LATER},
        {"failed_at": LATER},
        {"discord_message_id": "123"},
        {"error": "boom"},
        {"status": PostStatus.SENT, "sent_at": LATER, "discord_message_id": "1"},
        {"claimed_at": datetime(2026, 11, 27, 23, 35)},
    ],
)
def test_criterion_8_non_fresh_record_raises_value_error_and_writes_nothing(
    store: SqliteStore, db: Path, bad: dict[str, Any]
) -> None:
    with pytest.raises(ValueError):
        store.claim_post(pre(**bad))
    assert _rows(db) == []
    assert store.get_post(KEY) is None


def test_criterion_8_invalid_record_on_existing_key_raises_and_leaves_row(
    store: SqliteStore, db: Path
) -> None:
    assert store.claim_post(pre())
    before = _rows(db)
    with pytest.raises(ValueError):
        store.claim_post(pre(status=PostStatus.SENT))
    assert _rows(db) == before


# ---- criterion 9 ----


def test_criterion_9_store_does_not_check_kind_specific_fields(store: SqliteStore) -> None:
    assert store.claim_post(pre("pregame:x", projection_id=None)) is True
    out = PostRecord("out:x", PostKind.OUT, "c", PostStatus.CLAIMED, "100-1", T)
    assert store.claim_post(out) is True
    assert store.get_post("pregame:x") == pre("pregame:x", projection_id=None)
    assert store.get_post("out:x") == out


# ---- criterion 10 ----


def test_criterion_10_get_post_missing_is_none(store: SqliteStore) -> None:
    assert store.get_post("missing") is None


# ---- criterion 11 ----


def test_criterion_11_claimed_posts_filter_and_order(store: SqliteStore) -> None:
    t30 = datetime(2026, 11, 27, 23, 30, tzinfo=UTC)
    assert store.claim_post(pre("pregame:b", "100-1", T))
    assert store.claim_post(pre("pregame:c", "100-1", t30))
    assert store.claim_post(pre("pregame:a", "100-1", T))
    assert store.claim_post(pre("pregame:z", "99-1", t30))
    assert store.claim_post(pre("pregame:s", "100-1", t30))
    store.mark_sent("pregame:s", "m", LATER)
    got = store.claimed_posts("100-1")
    assert [p.post_key for p in got] == ["pregame:c", "pregame:a", "pregame:b"]
    assert all(p.status is PostStatus.CLAIMED and p.run_id == "100-1" for p in got)
    assert store.claimed_posts("nope") == []


# ---- criterion 12 ----


def test_criterion_12_abandon_stale_claims_touches_only_claimed_of_other_runs(
    store: SqliteStore, db: Path
) -> None:
    store.claim_post(pre("k1", "99-1"))
    store.claim_post(pre("k2", "99-1"))
    store.claim_post(pre("k3", "100-1"))
    store.claim_post(pre("k4", "99-1"))
    store.mark_sent("k4", "mid", LATER)
    store.claim_post(pre("k5", "99-1"))
    store.mark_failed("k5", "err", LATER)
    before = {r[0]: r for r in _rows(db)}
    assert store.abandon_stale_claims("100-1") == 2
    after = {r[0]: r for r in _rows(db)}
    status_idx = [c[0] for c in POST_COLUMNS].index("status")
    for k in ("k1", "k2"):
        expected = list(before[k])
        expected[status_idx] = "abandoned"
        assert list(after[k]) == expected
        got = store.get_post(k)
        assert got is not None
        assert got.status is PostStatus.ABANDONED
        assert (got.sent_at, got.failed_at, got.discord_message_id, got.error) == (
            None,
            None,
            None,
            None,
        )
    for k in ("k3", "k4", "k5"):
        assert after[k] == before[k]
    assert store.get_post("k3").status is PostStatus.CLAIMED  # type: ignore[union-attr]
    assert store.abandon_stale_claims("100-1") == 0


def test_criterion_12_abandoned_key_cannot_be_reclaimed_or_marked(store: SqliteStore) -> None:
    store.claim_post(pre("k1", "99-1"))
    store.abandon_stale_claims("100-1")
    assert store.claim_post(pre("k1", "100-1")) is False
    with pytest.raises(StoreConflictError):
        store.mark_sent("k1", "m", LATER)


# ---- criterion 13 ----


def test_criterion_13_mark_sent(store: SqliteStore, db: Path) -> None:
    store.claim_post(pre())
    store.mark_sent(KEY, "1310000000000000001", LATER)
    got = store.get_post(KEY)
    assert got is not None
    assert got.status is PostStatus.SENT
    assert got.discord_message_id == "1310000000000000001"
    assert got.sent_at == LATER
    assert got.sent_at.utcoffset() == timedelta(0)
    assert got.failed_at is None
    assert got.error is None
    assert got.content == "text" and got.run_id == "100-1" and got.claimed_at == T
    assert _query(db, "SELECT sent_at FROM posts") == [("2026-11-27T23:36:00+00:00",)]


# ---- criterion 14 ----


def test_criterion_14_mark_failed(store: SqliteStore, db: Path) -> None:
    store.claim_post(pre())
    store.mark_failed(KEY, "HTTP 500", LATER)
    got = store.get_post(KEY)
    assert got is not None
    assert got.status is PostStatus.FAILED
    assert got.error == "HTTP 500"
    assert got.failed_at == LATER
    assert got.sent_at is None
    assert got.discord_message_id is None
    assert _query(db, "SELECT failed_at FROM posts") == [("2026-11-27T23:36:00+00:00",)]


# ---- criterion 15 ----


@pytest.mark.parametrize("final", ["sent", "failed", "abandoned"])
@pytest.mark.parametrize("mark", ["mark_sent", "mark_failed"])
def test_criterion_15_mark_on_final_post_raises_conflict_and_changes_nothing(
    store: SqliteStore, db: Path, final: str, mark: str
) -> None:
    _make_status(store, KEY, final)
    before = _rows(db)
    with pytest.raises(StoreConflictError) as exc:
        getattr(store, mark)(KEY, "second", LATER + timedelta(hours=1))
    assert not isinstance(exc.value, sqlite3.Error)
    assert _rows(db) == before
    got = store.get_post(KEY)
    assert got is not None and got.status.value == final


@pytest.mark.parametrize("mark", ["mark_sent", "mark_failed"])
def test_criterion_15_mark_on_missing_key_raises_conflict_and_writes_nothing(
    store: SqliteStore, db: Path, mark: str
) -> None:
    with pytest.raises(StoreConflictError) as exc:
        getattr(store, mark)("missing", "x", LATER)
    assert not isinstance(exc.value, sqlite3.Error)
    assert _rows(db) == []


def test_criterion_15_sent_post_keeps_first_message_id_and_sent_at(
    store: SqliteStore, db: Path
) -> None:
    store.claim_post(pre())
    store.mark_sent(KEY, "first", LATER)
    with pytest.raises(StoreConflictError):
        store.mark_sent(KEY, "second", LATER + timedelta(hours=2))
    got = store.get_post(KEY)
    assert got is not None
    assert (got.discord_message_id, got.sent_at) == ("first", LATER)


# ---- criterion 16 / 17 ----


def _game(gid: str, game_date: date, tip: datetime) -> ScheduledGame:
    return ScheduledGame(gid, "2026-27", game_date, tip, 1610612743, 1610612738, GameStatus.FINAL)


def _sent(
    store: SqliteStore, key: str, kind: PostKind, gid: str | None, status: str = "sent"
) -> None:
    rec = pre(key, kind=kind, game_id=gid)
    assert store.claim_post(rec)
    if status == "sent":
        store.mark_sent(key, "m-" + key, LATER)
    elif status == "failed":
        store.mark_failed(key, "e", LATER)


def test_criterion_16_sent_pregame_posts_on_filters_and_orders(store: SqliteStore) -> None:
    g0 = _game("G0000", date(2026, 11, 27), datetime(2026, 11, 28, 0, 0, tzinfo=UTC))
    g1 = _game("G0100", date(2026, 11, 27), datetime(2026, 11, 28, 1, 0, tzinfo=UTC))
    g2 = _game("G2800", date(2026, 11, 28), datetime(2026, 11, 28, 23, 0, tzinfo=UTC))
    store.upsert_games([g0, g1, g2], T)
    _sent(store, "pregame:a-for-0100", PostKind.PREGAME, "G0100")  # sorts first, tips later
    _sent(store, "pregame:b-for-0000", PostKind.PREGAME, "G0000")
    _sent(store, "out:G0000:1", PostKind.OUT, "G0000")
    _sent(store, "pregame:c-claimed", PostKind.PREGAME, "G0000", status="claimed")
    _sent(store, "pregame:d-failed", PostKind.PREGAME, "G0000", status="failed")
    _sent(store, "pregame:e-1128", PostKind.PREGAME, "G2800")
    ev = PostRecord(
        "eval:2026-11-27", PostKind.EVAL, "e", PostStatus.CLAIMED, "100-1", T,
        eval_date=date(2026, 11, 27),
    )  # fmt: skip
    store.claim_post(ev)
    store.mark_sent(ev.post_key, "m-eval", LATER)
    got = store.sent_pregame_posts_on(date(2026, 11, 27))
    assert [p.post_key for p in got] == ["pregame:b-for-0000", "pregame:a-for-0100"]
    assert all(p.kind is PostKind.PREGAME and p.status is PostStatus.SENT for p in got)
    assert [p.post_key for p in store.sent_pregame_posts_on(date(2026, 11, 28))] == [
        "pregame:e-1128"
    ]
    assert store.sent_pregame_posts_on(date(2026, 11, 29)) == []


def test_criterion_16_dated_by_game_date_not_utc_tipoff_date(store: SqliteStore) -> None:
    # tip-off is on 11-28 UTC but the game_date is 11-27.
    store.upsert_games(
        [_game("GX", date(2026, 11, 27), datetime(2026, 11, 28, 2, 0, tzinfo=UTC))], T
    )
    _sent(store, "pregame:x", PostKind.PREGAME, "GX")
    assert [p.post_key for p in store.sent_pregame_posts_on(date(2026, 11, 27))] == ["pregame:x"]
    assert store.sent_pregame_posts_on(date(2026, 11, 28)) == []


def test_criterion_16_post_with_unknown_game_is_not_returned(store: SqliteStore) -> None:
    _sent(store, "pregame:orphan", PostKind.PREGAME, "NOGAME")
    assert store.sent_pregame_posts_on(date(2026, 11, 27)) == []


def test_criterion_17_same_game_ordered_by_post_key(store: SqliteStore) -> None:
    store.upsert_games(
        [_game("G1", date(2026, 11, 27), datetime(2026, 11, 28, 0, 0, tzinfo=UTC))], T
    )
    _sent(store, "pregame:G1:z", PostKind.PREGAME, "G1")
    _sent(store, "pregame:G1:a", PostKind.PREGAME, "G1")
    _sent(store, "pregame:G1:m", PostKind.PREGAME, "G1")
    got = store.sent_pregame_posts_on(date(2026, 11, 27))
    assert [p.post_key for p in got] == ["pregame:G1:a", "pregame:G1:m", "pregame:G1:z"]


# ---- criterion 18 ----


def test_criterion_18_store_declares_post_methods_with_design_signatures() -> None:
    expected: dict[str, tuple[list[str], dict[str, object]]] = {
        "get_post": (["post_key"], {"post_key": str, "return": PostRecord | None}),
        "claim_post": (["post"], {"post": PostRecord, "return": bool}),
        "claimed_posts": (["run_id"], {"run_id": str, "return": list[PostRecord]}),
        "abandon_stale_claims": (
            ["current_run_id"],
            {"current_run_id": str, "return": int},
        ),
        "mark_sent": (
            ["post_key", "message_id", "at"],
            {"post_key": str, "message_id": str, "at": datetime, "return": type(None)},
        ),
        "mark_failed": (
            ["post_key", "error", "at"],
            {"post_key": str, "error": str, "at": datetime, "return": type(None)},
        ),
        "sent_pregame_posts_on": (
            ["game_date"],
            {"game_date": date, "return": list[PostRecord]},
        ),
    }
    for name, (params, hints) in expected.items():
        fn = getattr(Store, name)
        assert [p for p in inspect.signature(fn).parameters if p != "self"] == params, name
        assert get_type_hints(fn) == hints, name
    s: Store = SqliteStore(":memory:")  # mypy strict checks conformance in CI
    assert s.get_post("x") is None
    s.close()  # type: ignore[attr-defined]


# ---- criterion 19 ----


def test_criterion_19_lint_format_mypy_gates_pass() -> None:
    for cmd in (
        [sys.executable, "-m", "ruff", "check", "."],
        [sys.executable, "-m", "ruff", "format", "--check", "."],
        [sys.executable, "-m", "mypy"],
    ):
        result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        assert result.returncode == 0, f"{cmd}\n{result.stdout}\n{result.stderr}"


# ---- design 2.4 / R6: at-most-once under a race ----


@pytest.mark.parametrize("round_", range(5))
def test_two_stores_racing_claim_post_exactly_one_wins(db: Path, round_: int) -> None:
    SqliteStore(db).close()
    key = f"pregame:race:{round_}"
    barrier = threading.Barrier(2)
    results: list[bool] = []
    errors: list[BaseException] = []

    def worker(run: str) -> None:
        try:
            s = SqliteStore(db)
            try:
                barrier.wait(timeout=10)
                results.append(s.claim_post(pre(key, run, content=f"from {run}")))
            finally:
                s.close()
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(r,)) for r in ("100-1", "100-2")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not errors, errors
    assert sorted(results) == [False, True]
    assert _query(db, "SELECT count(*) FROM posts WHERE post_key = ?", (key,)) == [(1,)]


def test_second_store_instance_sees_first_claim_as_false(db: Path) -> None:
    a = SqliteStore(db)
    b = SqliteStore(db)
    assert a.claim_post(pre()) is True
    assert b.claim_post(pre(run="other")) is False
    a.mark_sent(KEY, "m", LATER)
    with pytest.raises(StoreConflictError):
        b.mark_failed(KEY, "late", LATER)
    got = b.get_post(KEY)
    assert got is not None and got.status is PostStatus.SENT
    a.close()
    b.close()


# ---- store test rules: no post table dropped, no exact member count ----


def test_store_has_no_delete_member_and_no_delete_or_drop_posts_sql() -> None:
    forbidden = ("delete", "remove", "drop", "purge", "clear")
    for cls in (Store, SqliteStore):
        bad = [n for n in dir(cls) if not n.startswith("_") and any(w in n for w in forbidden)]
        assert bad == [], (cls.__name__, bad)
    for rel in ("sqlite_store.py", "migrations.py"):
        src = (ROOT / "nba_bot" / "storage" / rel).read_text(encoding="utf-8")
        assert not re.search(r"DELETE\s+FROM\s+posts\b", src, re.IGNORECASE), rel
        assert not re.search(r"DROP\s+TABLE\s+(IF\s+EXISTS\s+)?posts\b", src, re.IGNORECASE), rel
