"""Validator tests for ticket scaffold/01, one or more per acceptance criterion."""

import importlib.metadata
import re
import socket
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest

import nba_bot
from nba_bot.cli import main

ROOT = Path(__file__).resolve().parents[2]


def _pyproject() -> dict[str, Any]:
    with (ROOT / "pyproject.toml").open("rb") as f:
        data: dict[str, Any] = tomllib.load(f)
    return data


def _name(req: str) -> str:
    return re.split(r"[=<>!~\[ ;]", req, maxsplit=1)[0].lower().replace("_", "-")


def _assert_pinned(reqs: list[str]) -> None:
    for req in reqs:
        assert re.fullmatch(r"[A-Za-z0-9_.\-]+==[A-Za-z0-9_.!+\-]+", req), req


def test_criterion_2_dependencies_pinned_and_exact() -> None:
    data = _pyproject()
    runtime = data["project"]["dependencies"]
    dev = data["project"]["optional-dependencies"]["dev"]
    build = data["build-system"]["requires"]
    _assert_pinned(runtime)
    _assert_pinned(dev)
    _assert_pinned(build)
    assert sorted(_name(r) for r in runtime) == ["nba-api", "requests"]
    assert sorted(_name(r) for r in dev) == sorted(
        ["pytest", "pytest-cov", "ruff", "mypy", "types-requests", "pyyaml", "types-pyyaml"]
    )
    assert list(data["project"]["optional-dependencies"]) == ["dev"]


def test_criterion_3_tool_config() -> None:
    tool = _pyproject()["tool"]
    assert tool["ruff"]["line-length"] == 100
    assert sorted(tool["ruff"]["lint"]["select"]) == sorted(["E", "F", "W", "I", "B", "UP", "ANN"])
    assert tool["mypy"]["strict"] is True
    assert tool["mypy"]["files"] == [
        "nba_bot",
        "tests",
        "telemetry/run_claude.py",
    ]
    overrides = tool["mypy"]["overrides"]
    flagged = [o for o in overrides if o.get("ignore_missing_imports") is True]
    modules = [
        m for o in flagged for m in ([o["module"]] if isinstance(o["module"], str) else o["module"])
    ]
    assert modules == ["nba_api.*"]
    assert tool["pytest"]["ini_options"]["testpaths"] == ["tests"]
    cov = tool["coverage"]
    assert cov["run"]["source"] == ["nba_bot"]
    assert cov["run"]["branch"] is True
    assert cov["report"]["fail_under"] == 80


def test_criterion_3_version_defined_once() -> None:
    project = _pyproject()["project"]
    assert "version" in project["dynamic"]
    assert "version" not in project
    assert importlib.metadata.version("nba-bot") == nba_bot.__version__
    assert re.fullmatch(r"\d+(\.\d+)*\S*", nba_bot.__version__)


def test_criterion_1_package_installed() -> None:
    result = subprocess.run(
        [sys.executable, "-c", "import nba_bot"],
        capture_output=True,
        text=True,
        cwd="/",
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert importlib.metadata.version("nba-bot") == nba_bot.__version__


@pytest.mark.parametrize(
    "cmd",
    [["ruff", "check", "."], ["ruff", "format", "--check", "."], ["mypy"]],
    ids=lambda c: " ".join(c),
)
# Kept on purpose: CI gates 1-2 run the same commands, but this is the named test that maps
# scaffold/01 criterion 9 to a check, and it gives the same result locally before a push.
def test_criterion_9_static_gates(cmd: list[str]) -> None:
    result = subprocess.run(
        [sys.executable, "-m", *cmd], capture_output=True, text=True, cwd=ROOT, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_criterion_4_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--version"]) == 0
    assert nba_bot.__version__ in capsys.readouterr().out


def test_criterion_5_help_flag(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--help"]) == 0
    assert "usage:" in capsys.readouterr().out


def test_criterion_6_bogus_flag_returns_2_without_systemexit() -> None:
    try:
        code = main(["--bogus"])
    except SystemExit:  # pragma: no cover
        pytest.fail("main() let SystemExit escape")
    assert code == 2


def test_criterion_7_python_dash_m_version() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "nba_bot", "--version"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=False,
    )
    assert result.returncode == 0
    assert nba_bot.__version__ in result.stdout


def test_criterion_7_python_dash_m_bogus_exit_code() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "nba_bot", "--bogus"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=False,
    )
    assert result.returncode == 2


def test_criterion_8_socket_connect_blocked_before_attempt() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        with pytest.raises(Exception) as info:  # noqa: B017
            sock.connect(("127.0.0.1", 9))
    finally:
        sock.close()
    assert not isinstance(info.value, OSError)


def test_criterion_8_socket_block_applies_to_other_hosts() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        with pytest.raises(Exception) as info:  # noqa: B017
            sock.connect(("203.0.113.1", 443))
    finally:
        sock.close()
    assert not isinstance(info.value, OSError)


def test_criterion_10_state_dir_is_gitignored() -> None:
    result = subprocess.run(
        ["git", "check-ignore", "state/nba_bot.sqlite3"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_criterion_11_readme_commands() -> None:
    text = (ROOT / "README.md").read_text()
    for cmd in [
        'pip install -e ".[dev]"',
        "ruff check .",
        "ruff format --check .",
        "mypy",
        "pytest",
    ]:
        assert cmd in text, cmd


def test_criterion_12_test_dirs_tracked_in_git() -> None:
    result = subprocess.run(
        ["git", "ls-files"], capture_output=True, text=True, cwd=ROOT, check=True
    )
    tracked = result.stdout.splitlines()
    for d in ["unit", "integration", "functional", "e2e", "fixtures"]:
        assert any(p.startswith(f"tests/{d}/") for p in tracked), d
