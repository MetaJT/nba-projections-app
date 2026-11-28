"""Unit tests for the telemetry launcher."""

import importlib.util
import os
import sys
from pathlib import Path
from types import ModuleType

import pytest

LAUNCHER = Path(__file__).resolve().parents[2] / "telemetry" / "run_claude.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("run_claude", LAUNCHER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rc = _load()


def test_telemetry_env_exact() -> None:
    assert dict(rc.TELEMETRY_ENV) == {
        "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
        "OTEL_METRICS_EXPORTER": "otlp",
        "OTEL_LOGS_EXPORTER": "otlp",
        "OTEL_EXPORTER_OTLP_PROTOCOL": "grpc",
        "OTEL_EXPORTER_OTLP_ENDPOINT": "http://localhost:4317",
    }


def test_build_env_overrides_and_does_not_mutate() -> None:
    base = {"PATH": "/usr/bin", "OTEL_METRICS_EXPORTER": "none"}
    result = rc.build_env(base)
    assert result == {"PATH": "/usr/bin", **rc.TELEMETRY_ENV}
    assert isinstance(result, dict)
    assert base == {"PATH": "/usr/bin", "OTEL_METRICS_EXPORTER": "none"}


def test_main_returns_127_when_claude_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    assert rc.main([]) == 127
    captured = capsys.readouterr()
    assert captured.out == ""
    lines = captured.err.splitlines()
    assert len(lines) == 1 and lines[0].strip()


def test_main_execs_claude_with_telemetry_env(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, list[str], dict[str, str]]] = []

    def fake(file: str, args: list[str], env: dict[str, str]) -> None:
        calls.append((file, args, env))

    monkeypatch.setattr(os, "execvpe", fake)
    rc.main(["-p", "say hi"])
    assert calls == [("claude", ["claude", "-p", "say hi"], rc.build_env(os.environ))]


def test_main_defaults_to_sys_argv(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(os, "execvpe", lambda f, a, e: calls.append(a))
    monkeypatch.setattr(sys, "argv", ["run_claude.py", "--version"])
    rc.main()
    assert calls == [["claude", "--version"]]
