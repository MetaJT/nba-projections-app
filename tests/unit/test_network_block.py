"""Unit test for the socket block."""

import socket

import pytest


def test_socket_connect_is_blocked() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        with pytest.raises(RuntimeError) as excinfo:
            sock.connect(("127.0.0.1", 9))
        assert not isinstance(excinfo.value, OSError)
    finally:
        sock.close()
