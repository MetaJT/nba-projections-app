"""Validator functional tests for ticket projection-data/09 (CLI criteria 14 and 15).

`main(["state", ...])` runs in the clone `work` of a throwaway bare `origin.git` (see
tests/state_git_harness.py). Each test names the criterion it checks. The hand-made
`meta.json` in criterion 15 is the point of that test, not captured data. Nothing touches a
real repository, the network or Discord.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from state_git_harness import StateRepos, make_repos

import nba_bot.cli as cli_mod
from nba_bot.cli import main

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "config" / "bot.toml"
BRANCH = "bot-data"
V1 = b"cli hardening one \x00"
V2 = b"cli hardening two \xff"


@pytest.fixture
def repos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> StateRepos:
    return make_repos(tmp_path, monkeypatch)


@pytest.fixture
def cli(repos: StateRepos, monkeypatch: pytest.MonkeyPatch) -> StateRepos:
    monkeypatch.chdir(repos.work)
    monkeypatch.setenv("BOT_CONFIG_PATH", str(CONFIG))
    monkeypatch.setenv("BOT_DB_PATH", str(repos.db))
    monkeypatch.setenv("BOT_STATE_BRANCH", BRANCH)
    monkeypatch.delenv("DISCORD_WEBHOOK_URL", raising=False)

    def _store_forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("the state commands must not open the store")

    monkeypatch.setattr(cli_mod, "SqliteStore", _store_forbidden)
    monkeypatch.setattr(cli_mod, "build_deps", _store_forbidden)
    return repos


def assert_one_state_error_line(captured_err: str) -> None:
    assert captured_err.endswith("\n")
    lines = captured_err.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("state error: ")
    assert "Traceback" not in captured_err


def test_criterion_14_oserror_with_a_line_break_from_mkdir_gives_exit_1_and_one_error_line(
    cli: StateRepos, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    original = Path.mkdir
    target = cli.db.parent

    def mkdir(self: Path, *args: object, **kwargs: object) -> None:
        if self == target:
            raise PermissionError("no\nway")
        original(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "mkdir", mkdir)
    assert main(["state", "pull"]) == 1
    assert_one_state_error_line(capfd.readouterr().err)
    assert not cli.meta.exists()


def test_criterion_14_oserror_reading_the_database_during_push_gives_exit_1_and_one_error_line(
    cli: StateRepos, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    cli.commit_state({"nba_bot.sqlite3": V1}, message="seed")
    assert main(["state", "pull"]) == 0
    cli.db.write_bytes(V2)
    before = cli.branch_sha(BRANCH)
    capfd.readouterr()
    original = Path.read_bytes
    target = cli.db

    def read_bytes(self: Path) -> bytes:
        if self == target:
            raise PermissionError("denied")
        return original(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    assert main(["state", "push", "--message", "m"]) == 1
    assert_one_state_error_line(capfd.readouterr().err)
    assert cli.branch_sha(BRANCH) == before


def test_criterion_15_hand_edited_fetch_head_lease_gives_exit_1_and_the_exact_refusal(
    cli: StateRepos, capfd: pytest.CaptureFixture[str]
) -> None:
    before = cli.commit_state({"nba_bot.sqlite3": V1}, message="seed")
    assert main(["state", "pull"]) == 0
    cli.db.write_bytes(V2)
    # Hand-edited: the lease is the ref name FETCH_HEAD instead of a sha.
    meta = json.loads(cli.meta.read_text())
    meta["remote_sha"] = "FETCH_HEAD"
    cli.meta.write_text(json.dumps(meta))
    capfd.readouterr()
    assert main(["state", "push", "--message", "m"]) == 1
    assert capfd.readouterr().err == "state error: no state pull for bot-data in this checkout\n"
    assert cli.branch_sha(BRANCH) == before
