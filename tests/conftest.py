"""Shared fixtures."""

import socket
from collections.abc import Iterator

import pytest


@pytest.fixture(autouse=True)
def block_network(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Make any socket connection attempt raise before it reaches the network."""

    def _blocked(*args: object, **kwargs: object) -> None:
        raise RuntimeError("network access is blocked in tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    yield
