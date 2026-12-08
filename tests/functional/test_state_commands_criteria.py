"""Validator functional tests for ticket projection-data/06 (CLI criteria 19 to 25).

`main(["state", ...])` runs in the clone `work` of a throwaway bare `origin.git` (see
tests/state_git_harness.py). Each test names the criterion it checks. The store and
`build_deps` are replaced with functions that fail if called, because the `state` commands
must never open the store. Nothing touches a real repository, the network or Discord.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, cast

import pytest
from state_git_harness import StateRepos, make_repos

import nba_bot.cli as cli_mod
from nba_bot.cli import Deps, main
from nba_bot.config import load_config
from nba_bot.ops.state_branch import StatePullError, StatePushError

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "config" / "bot.toml"
BRANCH = "bot-data"
V1 = b"cli database one \x00"
V2 = b"cli database two \xff"


@pytest.fixture
def repos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> StateRepos:
    return make_repos(tmp_path, monkeypatch)


@pytest.fixture
def cli(repos: StateRepos, monkeypatch: pytest.MonkeyPatch) -> StateRepos:
    """Point the CLI at the clone and make any store or `build_deps` use fail."""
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


def write_db(repos: StateRepos, data: bytes) -> None:
    repos.db.parent.mkdir(parents=True, exist_ok=True)
    repos.db.write_bytes(data)


def seed(repos: StateRepos, data: bytes = V1, message: str = "seed", branch: str = BRANCH) -> str:
    return repos.commit_state({"nba_bot.sqlite3": data}, message=message, branch=branch)


def commit_message(repos: StateRepos, branch: str = BRANCH) -> str:
    sha = repos.branch_sha(branch)
    assert sha is not None
    return repos.commit_info(sha)["message"]


def assert_one_state_error_line(captured_err: str) -> None:
    assert captured_err.endswith("\n")
    lines = captured_err.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("state error: ")
    assert "Traceback" not in captured_err


def test_criterion_19_state_pull_without_branch_returns_0_and_never_opens_the_store(
    cli: StateRepos, capfd: pytest.CaptureFixture[str]
) -> None:
    assert main(["state", "pull"]) == 0
    assert not cli.db.exists()
    assert json.loads(cli.meta.read_text()) == {
        "branch": "bot-data",
        "remote_sha": None,
        "db_sha256": None,
    }
    assert capfd.readouterr().err == ""


def test_criterion_20_state_push_publishes_the_message_then_is_a_noop_when_unchanged(
    cli: StateRepos,
) -> None:
    assert main(["state", "pull"]) == 0
    write_db(cli, V1)
    assert main(["state", "push", "--message", "backfill"]) == 0
    first = cli.branch_sha(BRANCH)
    assert first is not None
    assert commit_message(cli) == "backfill"
    assert cli.blob(first, "nba_bot.sqlite3") == V1
    cli.reset_log()
    assert main(["state", "push", "--message", "backfill"]) == 0
    assert cli.branch_sha(BRANCH) == first
    assert cli.calls() == []


def test_criterion_21_branch_comes_from_bot_state_branch_and_bot_data_is_not_created(
    cli: StateRepos, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BOT_STATE_BRANCH", "other-data")
    assert main(["state", "pull"]) == 0
    assert json.loads(cli.meta.read_text())["branch"] == "other-data"
    write_db(cli, V1)
    assert main(["state", "push", "--message", "m"]) == 0
    assert cli.heads() == {"main", "other-data"}
    assert cli.branch_sha("bot-data") is None
    assert cli.branch_sha("other-data") is not None


def test_criterion_22_state_pull_and_push_without_origin_return_1_with_one_error_line(
    cli: StateRepos, capfd: pytest.CaptureFixture[str]
) -> None:
    s = seed(cli)
    assert main(["state", "pull"]) == 0
    capfd.readouterr()
    cli.git("remote", "remove", "origin")
    assert main(["state", "pull"]) == 1
    assert_one_state_error_line(capfd.readouterr().err)
    assert not cli.meta.exists()

    cli.git("remote", "add", "origin", str(cli.origin))
    write_db(cli, b"empty database made after the failed pull")
    assert main(["state", "push", "--message", "m"]) == 1
    assert_one_state_error_line(capfd.readouterr().err)
    assert cli.branch_sha(BRANCH) == s
    assert cli.blob(s, "nba_bot.sqlite3") == V1


def test_criterion_23_lease_failure_returns_1_with_one_error_line(
    cli: StateRepos, capfd: pytest.CaptureFixture[str]
) -> None:
    seed(cli, V1)
    assert main(["state", "pull"]) == 0
    write_db(cli, V2)
    other = cli.commit_state({"nba_bot.sqlite3": b"someone else"}, message="theirs")
    capfd.readouterr()
    assert main(["state", "push", "--message", "m"]) == 1
    assert_one_state_error_line(capfd.readouterr().err)
    assert cli.branch_sha(BRANCH) == other


def test_criterion_23_pull_error_newlines_become_spaces(
    cli: StateRepos, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    def failing_pull(*args: object, **kwargs: object) -> None:
        raise StatePullError("a\nb")

    monkeypatch.setattr(cli_mod, "pull_state", failing_pull)
    assert main(["state", "pull"]) == 1
    captured = capfd.readouterr()
    assert captured.err == "state error: a b\n"
    assert captured.out == ""


def test_criterion_23_every_line_break_kind_becomes_one_space_in_a_push_error(
    cli: StateRepos, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    def failing_push(*args: object, **kwargs: object) -> bool:
        raise StatePushError("a\r\nb\rc\nd")

    monkeypatch.setattr(cli_mod, "push_state", failing_push)
    assert main(["state", "push", "--message", "m"]) == 1
    assert capfd.readouterr().err == "state error: a b c d\n"


def test_criterion_24_state_with_no_action_prints_help_to_stderr_and_returns_2(
    cli: StateRepos, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("must not be reached")

    monkeypatch.setattr(cli_mod, "Deps", forbidden)
    monkeypatch.setattr(cli_mod, "load_config", forbidden)
    assert main(["state"]) == 2
    captured = capfd.readouterr()
    assert captured.out == ""
    assert "usage:" in captured.err
    assert "pull" in captured.err and "push" in captured.err
    assert not cli.meta.exists()
    assert cli.calls() == []


def test_criterion_24_state_push_without_message_returns_2(
    cli: StateRepos, capfd: pytest.CaptureFixture[str]
) -> None:
    write_db(cli, V1)
    assert main(["state", "push"]) == 2
    err = capfd.readouterr().err
    assert "--message" in err
    assert cli.calls() == []


def test_criterion_25_injected_deps_config_supplies_db_path_and_load_config_is_not_called(
    repos: StateRepos, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    custom = tmp_path / "custom" / "elsewhere.sqlite3"
    config = load_config(CONFIG, {"BOT_DB_PATH": str(custom), "BOT_STATE_BRANCH": "injected-data"})
    assert config.db_path == custom
    deps = Deps(
        config=config,
        store=cast(Any, None),
        stats_provider=cast(Any, None),
        status_provider=cast(Any, None),
        clock=cast(Any, None),
    )

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("must not be reached")

    monkeypatch.setattr(cli_mod, "load_config", forbidden)
    monkeypatch.setattr(cli_mod, "SqliteStore", forbidden)
    monkeypatch.setattr(cli_mod, "build_deps", forbidden)
    monkeypatch.chdir(repos.work)
    repos.commit_state({"elsewhere.sqlite3": V1}, branch="injected-data")

    assert main(["state", "pull"], deps) == 0
    assert custom.read_bytes() == V1
    assert json.loads((custom.parent / "meta.json").read_text()) == {
        "branch": "injected-data",
        "remote_sha": repos.branch_sha("injected-data"),
        "db_sha256": hashlib.sha256(V1).hexdigest(),
    }
    assert not repos.db.exists()
