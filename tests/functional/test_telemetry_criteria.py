"""Validator tests for ticket scaffold/04, one or more per acceptance criterion.

Amended (round 2) for the launcher design. The collector YAML is read with yaml.safe_load.
Files are read lazily so a missing file fails its own criterion, not
collection. Criteria 1, 2, 10 and 11 are also covered by tests/unit/test_run_claude.py; the
tests here check them from the outside (loaded by path, and by running the launcher as a
script against a fake `claude`). Criteria 8 and 9 are MANUAL checks run by Jordan and are not
automated here.
"""

import ast
import os
import re
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable, Mapping
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import urlparse

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
LAUNCHER_PATH = ROOT / "telemetry" / "run_claude.py"
SETTINGS_PATH = ROOT / ".claude" / "settings.json"
COLLECTOR_PATH = ROOT / "telemetry" / "otel-collector.yaml"
DOC_PATH = ROOT / "docs" / "ops" / "telemetry.md"
LOCAL_HOSTS = {"localhost", "127.0.0.1"}


def _doc() -> str:
    return DOC_PATH.read_text()


def _collector() -> dict[str, Any]:
    parsed = yaml.safe_load(COLLECTOR_PATH.read_text())
    assert isinstance(parsed, dict)
    return parsed


def _file_exporter_path() -> str:
    """The one place that reads the file exporter's path from the parsed collector config."""
    path = _collector()["exporters"]["file"]["path"]
    assert isinstance(path, str)
    return path


def _env(load_launcher: Callable[[], ModuleType]) -> Mapping[str, str]:
    env: Mapping[str, str] = load_launcher().TELEMETRY_ENV
    return env


# Criterion 1
def test_c1_telemetry_env_exact(load_launcher: Callable[[], ModuleType]) -> None:
    assert dict(_env(load_launcher)) == {
        "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
        "OTEL_METRICS_EXPORTER": "otlp",
        "OTEL_LOGS_EXPORTER": "otlp",
        "OTEL_EXPORTER_OTLP_PROTOCOL": "grpc",
        "OTEL_EXPORTER_OTLP_ENDPOINT": "http://localhost:4317",
    }


# Criterion 2
def test_c2_build_env_launcher_wins_adds_nothing_and_does_not_mutate(
    load_launcher: Callable[[], ModuleType],
) -> None:
    mod = load_launcher()
    base = {"PATH": "/usr/bin", "OTEL_METRICS_EXPORTER": "none"}
    result = mod.build_env(base)
    assert isinstance(result, dict)
    assert result == {"PATH": "/usr/bin", **mod.TELEMETRY_ENV}
    assert base == {"PATH": "/usr/bin", "OTEL_METRICS_EXPORTER": "none"}
    assert result is not base


# Criterion 3
def test_c3_no_secret_like_keys_or_values(load_launcher: Callable[[], ModuleType]) -> None:
    pattern = re.compile(r"TOKEN|KEY|SECRET|HEADERS|Authorization", re.I)
    for k, v in _env(load_launcher).items():
        assert not pattern.search(k), k
        assert not pattern.search(v), f"{k}={v}"


def test_c3_no_prompt_logging_in_source(load_launcher: Callable[[], ModuleType]) -> None:
    mod_text = LAUNCHER_PATH.read_text()
    # The names appear only in STRIPPED_ENV, never in the settings the launcher turns on.
    assert mod_text.count("OTEL_LOG_USER_PROMPTS") == 1
    assert "OTEL_LOG_USER_PROMPTS" not in _env(load_launcher)


def test_c3_launcher_imports_only_stdlib() -> None:
    tree = ast.parse(LAUNCHER_PATH.read_text())
    tops: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            tops |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "relative import in launcher"
            assert node.module
            tops.add(node.module.split(".")[0])
    assert tops
    assert tops <= sys.stdlib_module_names, tops - sys.stdlib_module_names


# Criterion 4
def _receiver_endpoint_and_protocol() -> tuple[str, str]:
    protocols = _collector()["receivers"]["otlp"]["protocols"]
    assert len(protocols) == 1, f"expected exactly one protocol, got {list(protocols)}"
    ((proto, settings),) = protocols.items()
    endpoint = settings["endpoint"]
    assert isinstance(endpoint, str)
    return proto, endpoint


def test_c4_receiver_host_is_local() -> None:
    _, endpoint = _receiver_endpoint_and_protocol()
    host, _, _port = endpoint.rpartition(":")
    assert host in LOCAL_HOSTS


def test_c4_receiver_port_and_protocol_match_launcher(
    load_launcher: Callable[[], ModuleType],
) -> None:
    proto, endpoint = _receiver_endpoint_and_protocol()
    port = int(endpoint.rpartition(":")[2])
    env = _env(load_launcher)
    assert port == urlparse(env["OTEL_EXPORTER_OTLP_ENDPOINT"]).port
    env_proto = env["OTEL_EXPORTER_OTLP_PROTOCOL"]
    assert {"grpc": "grpc", "http/protobuf": "http", "http/json": "http"}[env_proto] == proto


# Criterion 5
def test_c5_file_exporter_path_under_telemetry_output() -> None:
    path = _file_exporter_path()
    assert path.startswith("telemetry/output/")
    assert ".." not in path


def test_c5_file_is_only_exporter() -> None:
    assert list(_collector()["exporters"]) == ["file"]


@pytest.mark.parametrize("pipeline", ["metrics", "logs"])
def test_c5_pipeline_uses_otlp_receiver_and_file_exporter(pipeline: str) -> None:
    body = _collector()["service"]["pipelines"][pipeline]
    assert body["receivers"] == ["otlp"]
    assert body["exporters"] == ["file"]


# Criterion 6
def test_c6_output_file_is_gitignored() -> None:
    result = subprocess.run(
        ["git", "check-ignore", _file_exporter_path()],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


# Criterion 7
def test_c7_doc_has_install_step() -> None:
    assert "otelcol-contrib" in _doc()
    assert re.search(r"^## Install", _doc(), re.M)
    assert re.search(r"brew install|releases", _doc())


def test_c7_doc_has_exact_start_command() -> None:
    assert "otelcol-contrib --config telemetry/otel-collector.yaml" in _doc()
    assert "repository root" in _doc()


def test_c7_doc_names_output_path() -> None:
    assert _file_exporter_path() in _doc()


def test_c7_doc_explains_stop() -> None:
    assert re.search(r"^## Stop", _doc(), re.M)
    assert re.search(r"Ctrl-C", _doc())


def test_c7_doc_says_gitignored_and_never_commit() -> None:
    assert "gitignored" in _doc()
    assert re.search(r"must never be committed", _doc())


def test_c7_doc_has_launch_command() -> None:
    assert "python telemetry/run_claude.py" in _doc()


def test_c7_doc_forbids_pasting_raw_records() -> None:
    doc = " ".join(_doc().split())
    assert "user.email" in doc
    assert "account ids" in doc
    assert re.search(r"[Nn]ever paste raw records", doc)
    for place in ("pull requests", "tickets", "docs/factory/*", "logs"):
        assert place in doc, place


def test_c7_doc_does_not_mention_project_settings() -> None:
    assert ".claude/settings.json" not in _doc()


# Criteria 8 and 9 are manual checks run by Jordan on his machine (collector, real claude,
# real network). They cannot run in CI; recorded here so the mapping is visible.
@pytest.mark.skip(reason="MANUAL criterion 8: launcher exports to the local collector")
def test_c8_manual_export_reaches_collector() -> None:
    raise AssertionError("manual")


@pytest.mark.skip(reason="MANUAL criterion 9: launcher works with the collector stopped")
def test_c9_manual_works_with_collector_stopped() -> None:
    raise AssertionError("manual")


def _run_launcher(path: str, *args: str) -> subprocess.CompletedProcess[str]:
    """Run the launcher as a script (the real `python telemetry/run_claude.py` path)."""
    env = {"PATH": path, "HOME": os.environ.get("HOME", "/"), "OTEL_METRICS_EXPORTER": "none"}
    return subprocess.run(
        [sys.executable, str(LAUNCHER_PATH), *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


# Criterion 10
def test_c10_script_exits_127_with_one_stderr_line_when_claude_missing(tmp_path: Path) -> None:
    result = _run_launcher(str(tmp_path), "-p", "say hi")
    assert result.returncode == 127
    assert result.stdout == ""
    lines = result.stderr.splitlines()
    assert len(lines) == 1 and lines[0].strip()


# Criterion 11 (end to end: a fake `claude` on PATH receives the args and the env)
def test_c11_script_execs_claude_with_args_and_telemetry_env(tmp_path: Path) -> None:
    fake = tmp_path / "claude"
    fake.write_text(
        "#!/bin/sh\n"
        'for a in "$@"; do echo "ARG=$a"; done\n'
        'echo "ENABLE=$CLAUDE_CODE_ENABLE_TELEMETRY"\n'
        'echo "METRICS=$OTEL_METRICS_EXPORTER"\n'
        'echo "LOGS=$OTEL_LOGS_EXPORTER"\n'
        'echo "PROTO=$OTEL_EXPORTER_OTLP_PROTOCOL"\n'
        'echo "ENDPOINT=$OTEL_EXPORTER_OTLP_ENDPOINT"\n'
        'echo "PATHSEEN=$PATH"\n'
        "exit 7\n"
    )
    fake.chmod(0o755)
    result = _run_launcher(str(tmp_path), "-p", "say hi")
    assert result.returncode == 7, result.stderr
    out = result.stdout.splitlines()
    assert out[:2] == ["ARG=-p", "ARG=say hi"]
    assert "ENABLE=1" in out
    assert "METRICS=otlp" in out  # launcher value overrides the inherited "none"
    assert "LOGS=otlp" in out
    assert "PROTO=grpc" in out
    assert "ENDPOINT=http://localhost:4317" in out
    assert f"PATHSEEN={tmp_path}" in out  # unrelated variables are preserved


# Criterion 12
def test_c12_settings_json_not_tracked_and_absent() -> None:
    tracked = subprocess.run(
        ["git", "ls-files", ".claude/settings.json"], cwd=ROOT, capture_output=True, text=True
    )
    assert tracked.returncode == 0
    assert tracked.stdout.strip() == ""
    assert not SETTINGS_PATH.exists()


def test_c12_pyproject_mypy_and_coverage_config() -> None:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert "telemetry/run_claude.py" in data["tool"]["mypy"]["files"]
    assert data["tool"]["coverage"]["run"]["source"] == ["nba_bot"]


# Criterion 12 also requires ruff check, ruff format --check, mypy and pytest to exit 0.
# ruff and mypy are asserted by test_scaffold_criteria.py::test_criterion_9_static_gates;
# pytest exiting 0 is this suite passing.


# Extra evidence for criteria 4 and 5: the real collector accepts the config.
@pytest.mark.skipif(shutil.which("otelcol-contrib") is None, reason="otelcol-contrib not installed")
def test_c4_c5_collector_validates_config() -> None:
    result = subprocess.run(
        ["otelcol-contrib", "validate", "--config", "telemetry/otel-collector.yaml"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
