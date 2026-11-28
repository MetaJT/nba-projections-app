"""Unit tests for the CLI."""

import runpy
import subprocess
import sys

import pytest

import nba_bot
from nba_bot.cli import main


def test_version_prints_version(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--version"]) == 0
    assert nba_bot.__version__ in capsys.readouterr().out


def test_help_prints_usage(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--help"]) == 0
    assert "usage:" in capsys.readouterr().out


def test_unknown_option_returns_2() -> None:
    assert main(["--bogus"]) == 2


def test_python_dash_m_version() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "nba_bot", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert nba_bot.__version__ in result.stdout


def test_main_module_exits_with_cli_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["nba_bot", "--version"])
    with pytest.raises(SystemExit) as excinfo:
        runpy.run_module("nba_bot", run_name="__main__")
    assert excinfo.value.code == 0
    assert nba_bot.__version__ in capsys.readouterr().out
