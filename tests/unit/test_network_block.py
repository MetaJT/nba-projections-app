"""Unit tests for the socket block."""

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


def test_socket_connect_ex_is_blocked() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        with pytest.raises(RuntimeError):
            sock.connect_ex(("127.0.0.1", 9))
    finally:
        sock.close()


def test_udp_sendto_is_blocked() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        with pytest.raises(RuntimeError):
            sock.sendto(b"x", ("127.0.0.1", 9))
    finally:
        sock.close()


def test_udp_sendmsg_is_blocked() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        with pytest.raises(RuntimeError):
            sock.sendmsg([b"x"], [], 0, ("127.0.0.1", 9))
    finally:
        sock.close()


def test_create_connection_is_blocked() -> None:
    with pytest.raises(RuntimeError):
        socket.create_connection(("127.0.0.1", 9))
