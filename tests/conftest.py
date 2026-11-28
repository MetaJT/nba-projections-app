"""Shared fixtures."""

import importlib.util
import socket
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType

import pytest

LAUNCHER_PATH = Path(__file__).resolve().parents[1] / "telemetry" / "run_claude.py"


@pytest.fixture(autouse=True)
def block_network(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Make any socket send or connect attempt raise before it reaches the network."""

    def _blocked(*args: object, **kwargs: object) -> None:
        raise RuntimeError("network access is blocked in tests")

    for name in ("connect", "connect_ex", "sendto", "sendmsg"):
        monkeypatch.setattr(socket.socket, name, _blocked)
    yield


@pytest.fixture
def load_launcher() -> Callable[[], ModuleType]:
    """Return a function that loads telemetry/run_claude.py by path as a fresh module."""

    def _load() -> ModuleType:
        spec = importlib.util.spec_from_file_location("run_claude_under_test", LAUNCHER_PATH)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    return _load
