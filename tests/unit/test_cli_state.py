"""Unit tests for the `state pull` and `state push` commands."""

from pathlib import Path

import pytest
from ingest_support import ROOT, config

from nba_bot import cli
from nba_bot.cli import Deps, main
from nba_bot.ops.state_branch import StatePullError, StatePushError


@pytest.fixture(autouse=True)
def isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in ("BOT_CONFIG_PATH", "BOT_DB_PATH", "BOT_STATE_BRANCH", "DISCORD_WEBHOOK_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)

    def no_store(*a: object, **k: object) -> None:
        raise AssertionError("the store or build_deps was used by a state command")

    monkeypatch.setattr(cli, "SqliteStore", no_store)
    monkeypatch.setattr(cli, "build_deps", no_store)


def deps_for(tmp_path: Path) -> Deps:
    from dataclasses import replace

    cfg = replace(config(), db_path=tmp_path / "s" / "x.sqlite3", state_branch="my-data")
    return Deps(cfg, None, None, None, None)  # type: ignore[arg-type]


def test_state_pull_calls_pull_state_with_cwd_branch_and_db_path_and_returns_0(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[tuple[Path, str, Path]] = []
    monkeypatch.setattr(cli, "pull_state", lambda *a: calls.append(a))
    assert main(["state", "pull"], deps_for(tmp_path)) == 0
    assert calls == [(tmp_path, "my-data", tmp_path / "s" / "x.sqlite3")]


def test_state_push_calls_push_state_with_message_and_returns_0_even_when_unchanged(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[tuple[Path, str, Path, str]] = []

    def fake(*a: object) -> bool:
        calls.append(a)  # type: ignore[arg-type]
        return False

    monkeypatch.setattr(cli, "push_state", fake)
    assert main(["state", "push", "--message", "backfill"], deps_for(tmp_path)) == 0
    assert calls == [(tmp_path, "my-data", tmp_path / "s" / "x.sqlite3", "backfill")]


def test_state_with_injected_deps_does_not_call_load_config(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def boom(*a: object) -> None:
        raise AssertionError("load_config called")

    monkeypatch.setattr(cli, "load_config", boom)
    monkeypatch.setattr(cli, "pull_state", lambda *a: None)
    assert main(["state", "pull"], deps_for(tmp_path)) == 0


def test_state_without_deps_reads_branch_and_db_path_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[tuple[Path, str, Path]] = []
    monkeypatch.setattr(cli, "pull_state", lambda *a: calls.append(a))
    monkeypatch.setenv("BOT_CONFIG_PATH", str(ROOT / "config" / "bot.toml"))
    monkeypatch.setenv("BOT_DB_PATH", str(tmp_path / "env.sqlite3"))
    monkeypatch.setenv("BOT_STATE_BRANCH", "env-data")
    assert main(["state", "pull"]) == 0
    assert calls == [(tmp_path, "env-data", tmp_path / "env.sqlite3")]


def test_state_without_deps_and_a_bad_config_prints_config_error_and_returns_2(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("BOT_CONFIG_PATH", str(tmp_path / "missing.toml"))
    assert main(["state", "pull"]) == 2
    assert capsys.readouterr().err.startswith("config error: ")


@pytest.mark.parametrize(
    ("argv", "target", "error"),
    [
        (["state", "pull"], "pull_state", StatePullError("a\r\nb\nc\rd")),
        (["state", "push", "--message", "m"], "push_state", StatePushError("x\ny")),
    ],
    ids=["pull", "push"],
)
def test_state_errors_print_one_state_error_line_without_newlines_and_return_1(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    target: str,
    error: Exception,
) -> None:
    def fail(*a: object) -> None:
        raise error

    monkeypatch.setattr(cli, target, fail)
    assert main(argv, deps_for(tmp_path)) == 1
    captured = capsys.readouterr()
    expected = {"pull": "state error: a b c d\n", "push": "state error: x y\n"}[argv[1]]
    assert captured.err == expected
    assert captured.out == ""


def test_state_with_no_action_prints_state_help_to_stderr_and_returns_2(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["state"]) == 2
    captured = capsys.readouterr()
    assert captured.err.startswith("usage: nba_bot state [-h] {pull,push} ...")
    assert captured.out == ""


def test_state_push_without_message_returns_2(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(cli, "push_state", lambda *a: pytest.fail("push_state called"))
    assert main(["state", "push"], deps_for(tmp_path)) == 2
