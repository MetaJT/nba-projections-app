"""Validator tests for ticket scaffold/04, one or more per acceptance criterion.

pyproject.toml is out of scope for this ticket, so PyYAML is not available: settings.json is
parsed with json and the collector YAML is read as text. Criteria 8 and 9 are manual checks
for Jordan and are not automated here.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlparse

import pytest

ROOT = Path(__file__).resolve().parents[2]
SETTINGS_PATH = ROOT / ".claude" / "settings.json"
COLLECTOR_PATH = ROOT / "telemetry" / "otel-collector.yaml"
DOC = (ROOT / "docs" / "ops" / "telemetry.md").read_text()
LOCAL_HOSTS = {"localhost", "127.0.0.1"}


def _code(text: str) -> str:
    """Drop comment-only lines so a commented-out setting cannot satisfy a check."""
    return "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))


SETTINGS = json.loads(SETTINGS_PATH.read_text())
ENV = SETTINGS.get("env", {})
YAML = _code(COLLECTOR_PATH.read_text())


def _block(text: str, name: str, indent: int) -> str:
    """Return the body of `name:` at the given indent (until the next line at <= indent)."""
    lines = text.splitlines()
    pat = re.compile(rf"^{' ' * indent}{re.escape(name)}:\s*(\S.*)?$")
    for i, ln in enumerate(lines):
        if pat.match(ln):
            body = []
            for nxt in lines[i + 1 :]:
                if nxt.strip() and len(nxt) - len(nxt.lstrip()) <= indent:
                    break
                body.append(nxt)
            return "\n".join(body)
    raise AssertionError(f"block {name!r} not found at indent {indent}")


# Criterion 1
def test_c1_settings_is_valid_json_with_only_env_key() -> None:
    assert list(SETTINGS) == ["env"]
    assert isinstance(SETTINGS["env"], dict)


# Criterion 2
def test_c2_env_enables_otlp_telemetry() -> None:
    assert ENV["CLAUDE_CODE_ENABLE_TELEMETRY"] == "1"
    assert ENV["OTEL_METRICS_EXPORTER"] == "otlp"
    assert ENV["OTEL_LOGS_EXPORTER"] == "otlp"
    assert ENV["OTEL_EXPORTER_OTLP_PROTOCOL"]


def test_c2_endpoint_host_is_local() -> None:
    assert urlparse(ENV["OTEL_EXPORTER_OTLP_ENDPOINT"]).hostname in LOCAL_HOSTS


# Criterion 3
def test_c3_no_secret_like_keys_or_values_and_no_prompt_logging() -> None:
    pattern = re.compile(r"TOKEN|KEY|SECRET|HEADERS|Authorization", re.I)
    for k, v in ENV.items():
        assert not pattern.search(k), k
        assert not pattern.search(str(v)), f"{k}={v}"
    assert "OTEL_LOG_USER_PROMPTS" not in ENV


# Criterion 4
def _receiver_endpoint_and_protocol() -> tuple[str, str]:
    otlp = _block(YAML, "otlp", 2)
    assert "protocols:" in otlp
    protocols = _block(otlp, "protocols", 4)
    found = re.findall(r"^\s{6}(grpc|http):", protocols, re.M)
    assert len(found) == 1, f"expected exactly one protocol, got {found}"
    m = re.search(r"endpoint:\s*['\"]?([^\s'\"]+)", protocols)
    assert m, "receiver has no endpoint"
    return found[0], m.group(1)


def test_c4_receiver_host_is_local() -> None:
    _, endpoint = _receiver_endpoint_and_protocol()
    host, _, _port = endpoint.rpartition(":")
    assert host in LOCAL_HOSTS


def test_c4_receiver_port_and_protocol_match_settings() -> None:
    proto, endpoint = _receiver_endpoint_and_protocol()
    port = int(endpoint.rpartition(":")[2])
    url = urlparse(ENV["OTEL_EXPORTER_OTLP_ENDPOINT"])
    assert port == url.port
    env_proto = ENV["OTEL_EXPORTER_OTLP_PROTOCOL"]
    assert {"grpc": "grpc", "http/protobuf": "http", "http/json": "http"}[env_proto] == proto


# Criterion 5
def test_c5_file_exporter_path_under_telemetry_output() -> None:
    exporters = _block(YAML, "exporters", 0)
    m = re.search(r"^\s+path:\s*['\"]?([^\s'\"]+)", _block(exporters, "file", 2), re.M)
    assert m, "file exporter has no path"
    path = m.group(1)
    assert path.startswith("telemetry/output/")
    assert ".." not in path


def test_c5_file_is_only_exporter() -> None:
    exporters = _block(YAML, "exporters", 0)
    assert re.findall(r"^  (\S+?):", exporters, re.M) == ["file"]


@pytest.mark.parametrize("pipeline", ["metrics", "logs"])
def test_c5_pipeline_uses_otlp_receiver_and_file_exporter(pipeline: str) -> None:
    pipelines = _block(_block(YAML, "service", 0), "pipelines", 2)
    body = _block(pipelines, pipeline, 4)
    receivers = re.search(r"receivers:\s*\[(.*?)\]", body)
    exporters = re.search(r"exporters:\s*\[(.*?)\]", body)
    assert receivers and exporters
    assert [s.strip() for s in receivers.group(1).split(",")] == ["otlp"]
    assert [s.strip() for s in exporters.group(1).split(",")] == ["file"]


# Criterion 6
def _configured_output_path() -> str:
    exporters = _block(YAML, "exporters", 0)
    m = re.search(r"path:\s*(\S+)", _block(exporters, "file", 2))
    assert m, "file exporter has no path"
    return m.group(1)


def test_c6_output_file_is_gitignored() -> None:
    result = subprocess.run(
        ["git", "check-ignore", _configured_output_path()],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


# Criterion 7
def test_c7_doc_has_install_step() -> None:
    assert "otelcol-contrib" in DOC
    assert re.search(r"^## Install", DOC, re.M)
    assert re.search(r"brew install|releases", DOC)


def test_c7_doc_has_exact_start_command() -> None:
    assert "otelcol-contrib --config telemetry/otel-collector.yaml" in DOC
    assert "repository root" in DOC


def test_c7_doc_names_output_path() -> None:
    assert _configured_output_path() in DOC


def test_c7_doc_explains_stop() -> None:
    assert re.search(r"^## Stop", DOC, re.M)
    assert re.search(r"Ctrl-C", DOC)


def test_c7_doc_says_gitignored_and_never_commit() -> None:
    assert "gitignored" in DOC
    assert re.search(r"must never be committed", DOC)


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
