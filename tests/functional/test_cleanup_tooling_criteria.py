"""Validator tests for ticket core/01 (cleanup: test tooling), one or more per criterion.

Criteria 7, 8 and 9 run the rewritten test files in a child pytest process against
temporary broken copies of the YAML files. A small plugin repoints the module-level path
constant of the file under test at the copy, so nothing broken is ever committed.
Criterion 2 (clean venv install) and criterion 15 (the ci check on the pull request) are
checked outside pytest; the in-suite part is noted on each test.
"""

import ast
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
FUNCTIONAL = ROOT / "tests" / "functional"
PYPROJECT = ROOT / "pyproject.toml"
RUFF = shutil.which(
    "ruff", path=str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", "")
)

PLUGIN = """
import json
import os
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _repoint(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in json.loads(os.environ["REPOINT"]).items():
        assert hasattr(request.module, name), f"{request.module.__name__} has no {name}"
        monkeypatch.setattr(request.module, name, Path(value))
"""


def _pyproject() -> dict[str, Any]:
    return tomllib.loads(PYPROJECT.read_text())


def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text())


def _defined_names(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(_tree(path)):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
    return names


def _calls_safe_load(path: Path) -> bool:
    return any(
        isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "safe_load"
        and isinstance(n.func.value, ast.Name)
        and n.func.value.id == "yaml"
        for n in ast.walk(_tree(path))
    )


def _run_pytest(
    tmp_path: Path, target: str, repoint: dict[str, Path], *selectors: str
) -> subprocess.CompletedProcess[str]:
    plugin_dir = tmp_path / "plug"
    plugin_dir.mkdir(exist_ok=True)
    (plugin_dir / "repoint_plugin.py").write_text(PLUGIN)
    env = {
        **os.environ,
        "PYTHONPATH": str(plugin_dir),
        "REPOINT": json.dumps({k: str(v) for k, v in repoint.items()}),
    }
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "-p",
        "repoint_plugin",
        target,
        "-q",
        "-p",
        "no:cacheprovider",
    ]
    for sel in selectors:
        cmd += ["-k", sel]
    return subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)


def _copy(src: str, dest: Path, old: str, new: str) -> Path:
    text = (ROOT / src).read_text()
    assert text.count(old) == 1, f"{old!r} must occur exactly once in {src}"
    dest.write_text(text.replace(old, new))
    return dest


# Criterion 1
def test_c1_dev_extra_has_exactly_one_pinned_pyyaml_and_types_pyyaml() -> None:
    dev = _pyproject()["project"]["optional-dependencies"]["dev"]
    yaml_pins = [d for d in dev if re.match(r"(?i)pyyaml\b", d)]
    types_pins = [d for d in dev if re.match(r"(?i)types-pyyaml\b", d)]
    assert len(yaml_pins) == 1 and re.fullmatch(r"pyyaml==[\w.]+", yaml_pins[0])
    assert len(types_pins) == 1 and re.fullmatch(r"types-PyYAML==[\w.]+", types_pins[0])


def test_c1_other_dependencies_unchanged() -> None:
    data = _pyproject()
    assert data["project"]["dependencies"] == ["nba_api==1.12.0", "requests==2.34.2"]
    assert data["build-system"]["requires"] == ["setuptools==84.2.1"]
    others = [
        d
        for d in data["project"]["optional-dependencies"]["dev"]
        if not re.match(r"(?i)(types-)?pyyaml\b", d)
    ]
    assert others == [
        "pytest==9.2.0",
        "pytest-cov==7.1.0",
        "ruff==0.17.6",
        "mypy==2.4.1",
        "types-requests==2.33.0.20261030",
    ]


# Criterion 2 (in-suite part; the clean-venv install is run by hand and reported)
def test_c2_yaml_importable_in_the_dev_environment() -> None:
    result = subprocess.run(
        [sys.executable, "-c", "import yaml"], capture_output=True, text=True, cwd=ROOT
    )
    assert result.returncode == 0, result.stderr


# Criterion 3
def test_c3_nba_bot_never_imports_yaml() -> None:
    files = list((ROOT / "nba_bot").rglob("*.py"))
    assert files
    for f in files:
        text = f.read_text()
        assert not re.search(r"^\s*(import\s+yaml|from\s+yaml)\b", text, re.M), f
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Import):
                assert all(a.name.split(".")[0] != "yaml" for a in node.names), f
            elif isinstance(node, ast.ImportFrom):
                assert (node.module or "").split(".")[0] != "yaml", f


# Criterion 4
def test_c4_ci_test_file_uses_safe_load_and_has_no_hand_parser() -> None:
    path = FUNCTIONAL / "test_ci_workflow_criteria.py"
    assert not _calls_safe_load(path)  # parsing lives in tests/conftest.py
    assert _calls_safe_load(ROOT / "tests" / "conftest.py")
    assert not {"_KEY", "_scalar", "_lines", "_parse"} & _defined_names(path)
    assert "test_parser_reads_steps_as_list_of_mappings" not in _defined_names(path)


# Criterion 5
def test_c5_ship_test_file_uses_conftest_helpers_and_has_no_hand_parser() -> None:
    path = FUNCTIONAL / "test_ship_workflow_criteria.py"
    assert not _calls_safe_load(path)  # parsing lives in tests/conftest.py (D15 ticket 08)
    assert _calls_safe_load(ROOT / "tests" / "conftest.py")
    imported = {
        alias.name
        for n in ast.walk(_tree(path))
        if isinstance(n, ast.ImportFrom) and n.module == "conftest"
        for alias in n.names
    }
    assert {"load_workflow", "workflow_triggers"} <= imported
    assert not {"_top_level_keys", "_top_block"} & _defined_names(path)


def test_c5_settings_entries_have_no_unread_element() -> None:
    path = FUNCTIONAL / "test_ship_workflow_criteria.py"
    tree = _tree(path)
    settings = [
        n
        for n in tree.body
        if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "SETTINGS" for t in n.targets)
    ]
    if not settings:
        return
    value = ast.literal_eval(settings[0].value)
    # Every element must be a plain pattern string, or if tuples remain, each element must
    # be used by a test: the only consumer iterates SETTINGS, so tuples are not allowed
    # unless the loop unpacks every element.
    assert all(isinstance(e, str) for e in value), "SETTINGS entries must be single patterns"


# Criterion 6
def test_c6_telemetry_test_file_uses_safe_load_and_one_path_reader() -> None:
    path = FUNCTIONAL / "test_telemetry_criteria.py"
    assert _calls_safe_load(path)
    assert not {"_block", "_configured_output_path"} & _defined_names(path)
    readers = []
    for fn in ast.walk(_tree(path)):
        if not isinstance(fn, ast.FunctionDef):
            continue
        for node in ast.walk(fn):
            if (
                isinstance(node, ast.Subscript)
                and isinstance(node.slice, ast.Constant)
                and node.slice.value == "path"
            ):
                readers.append(fn.name)
                break
    assert len(readers) == 1, readers


# Criterion 7
def test_c7_ci_criterion_1_fails_without_workflow_dispatch(tmp_path: Path) -> None:
    broken = _copy(
        ".github/workflows/ci.yml",
        tmp_path / "ci.yml",
        "workflow_dispatch",
        "merge_group",
    )
    result = _run_pytest(
        tmp_path,
        "tests/functional/test_ci_workflow_criteria.py",
        {"WORKFLOW": broken},
        "criterion_1",
    )
    assert result.returncode != 0, result.stdout
    assert "failed" in result.stdout


def test_c7_ci_file_passes_unmodified(tmp_path: Path) -> None:
    result = _run_pytest(
        tmp_path,
        "tests/functional/test_ci_workflow_criteria.py",
        {"WORKFLOW": ROOT / ".github/workflows/ci.yml"},
    )
    assert result.returncode == 0, result.stdout + result.stderr


# Criterion 8
def test_c8_ship_criterion_1_fails_with_requested_type(tmp_path: Path) -> None:
    broken = _copy(".github/workflows/ship.yml", tmp_path / "ship.yml", "[created]", "[requested]")
    result = _run_pytest(
        tmp_path,
        "tests/functional/test_ship_workflow_criteria.py",
        {"SHIP_PATH": broken},
        "test_c1_",
    )
    assert result.returncode != 0, result.stdout
    assert "test_c1_trigger_is_only_issue_comment_created" in result.stdout


def test_c8_ship_file_passes_unmodified(tmp_path: Path) -> None:
    result = _run_pytest(
        tmp_path,
        "tests/functional/test_ship_workflow_criteria.py",
        {"SHIP_PATH": ROOT / ".github/workflows/ship.yml"},
    )
    assert result.returncode == 0, result.stdout + result.stderr


# Criterion 9
def _collector_copy(tmp_path: Path, new_path_line: str) -> Path:
    return _copy(
        "telemetry/otel-collector.yaml",
        tmp_path / "otel-collector.yaml",
        "path: telemetry/output/claude-code.json",
        new_path_line,
    )


def test_c9_quoted_exporter_path_passes_telemetry_c5_c6_c7(tmp_path: Path) -> None:
    copy = _collector_copy(tmp_path, 'path: "telemetry/output/claude-code.json"')
    result = _run_pytest(
        tmp_path,
        "tests/functional/test_telemetry_criteria.py",
        {"COLLECTOR_PATH": copy},
        "test_c5 or test_c6 or test_c7",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "passed" in result.stdout


def test_c9_tmp_exporter_path_fails_telemetry_c5(tmp_path: Path) -> None:
    copy = _collector_copy(tmp_path, "path: /tmp/claude-code.json")
    result = _run_pytest(
        tmp_path,
        "tests/functional/test_telemetry_criteria.py",
        {"COLLECTOR_PATH": copy},
        "test_c5",
    )
    assert result.returncode != 0, result.stdout
    assert "test_c5_file_exporter_path_under_telemetry_output" in result.stdout


# Criterion 10
def test_c10_shared_launcher_loader_in_conftest_only() -> None:
    conftest = (ROOT / "tests" / "conftest.py").read_text()
    assert "spec_from_file_location" in conftest and "run_claude.py" in conftest
    assert conftest.count("spec_from_file_location(") == 1
    for rel in ("tests/unit/test_run_claude.py", "tests/functional/test_telemetry_criteria.py"):
        assert "spec_from_file_location" not in (ROOT / rel).read_text(), rel


# Criterion 11
def test_c11_connect_ex_raises_runtime_error() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        with pytest.raises(RuntimeError):
            sock.connect_ex(("127.0.0.1", 9))
    finally:
        sock.close()


# Criterion 12
def test_c12_udp_sendto_raises_runtime_error() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        with pytest.raises(RuntimeError):
            sock.sendto(b"x", ("127.0.0.1", 9))
    finally:
        sock.close()


def test_c12_udp_sendmsg_raises_runtime_error() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        with pytest.raises(RuntimeError):
            sock.sendmsg([b"x"], [], 0, ("127.0.0.1", 9))
    finally:
        sock.close()


# Criterion 13
def test_c13_create_connection_raises_runtime_error() -> None:
    with pytest.raises(RuntimeError):
        socket.create_connection(("127.0.0.1", 9))


# Criterion 14
def test_c14_ruff_excludes_markdown_only_in_format_not_docs() -> None:
    ruff = _pyproject()["tool"]["ruff"]
    for key in ("exclude", "extend-exclude"):
        for entry in ruff.get(key, []):
            assert entry.rstrip("/") != "docs", (key, entry)
    fmt = ruff["format"]
    assert "*.md" in fmt.get("exclude", []) + fmt.get("extend-exclude", [])


@pytest.mark.skipif(RUFF is None, reason="ruff not installed")
def test_c14_ruff_runs_clean_over_docs_with_the_narrow_exclude() -> None:
    assert RUFF is not None
    for cmd in ([RUFF, "check", "docs"], [RUFF, "format", "--check", "docs"]):
        result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        assert result.returncode == 0, result.stdout + result.stderr
