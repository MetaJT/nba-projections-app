"""Unit tests for the telemetry launcher."""

import os
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest


@pytest.fixture
def rc(load_launcher: Callable[[], ModuleType]) -> ModuleType:
    return load_launcher()


def test_telemetry_env_exact(rc: ModuleType) -> None:
    assert dict(rc.TELEMETRY_ENV) == {
        "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
        "OTEL_METRICS_EXPORTER": "otlp",
        "OTEL_LOGS_EXPORTER": "otlp",
        "OTEL_EXPORTER_OTLP_PROTOCOL": "grpc",
        "OTEL_EXPORTER_OTLP_ENDPOINT": "http://localhost:4317",
    }


def test_build_env_overrides_and_does_not_mutate(rc: ModuleType) -> None:
    base = {"PATH": "/usr/bin", "OTEL_METRICS_EXPORTER": "none"}
    result = rc.build_env(base)
    assert result == {"PATH": "/usr/bin", **rc.TELEMETRY_ENV}
    assert isinstance(result, dict)
    assert base == {"PATH": "/usr/bin", "OTEL_METRICS_EXPORTER": "none"}


def test_main_returns_127_when_claude_missing(
    rc: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    assert rc.main([]) == 127
    captured = capsys.readouterr()
    assert captured.out == ""
    lines = captured.err.splitlines()
    assert len(lines) == 1 and lines[0].strip()


def test_main_execs_claude_with_telemetry_env(
    rc: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, list[str], dict[str, str]]] = []

    def fake(file: str, args: list[str], env: dict[str, str]) -> None:
        calls.append((file, args, env))

    monkeypatch.setattr(os, "execvpe", fake)
    rc.main(["-p", "say hi"])
    assert calls == [("claude", ["claude", "-p", "say hi"], rc.build_env(os.environ))]


def test_main_defaults_to_sys_argv(rc: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(os, "execvpe", lambda f, a, e: calls.append(a))
    monkeypatch.setattr(sys, "argv", ["run_claude.py", "--version"])
    rc.main()
    assert calls == [["claude", "--version"]]
