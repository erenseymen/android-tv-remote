"""Tests for the ADB connection."""

from types import SimpleNamespace

import pytest

from gnome_adb_tv_remote.core.adb_client import _fail_on_closed_connection


def _device(*reads: bytes):
    data = iter(reads)
    transport = SimpleNamespace(bulk_read=lambda numbytes, timeout_s: next(data))
    return SimpleNamespace(_io_manager=SimpleNamespace(_transport=transport)), transport


def test_closed_connection_fails_at_once():
    device, transport = _device(b"abc", b"")
    _fail_on_closed_connection(device)
    assert transport.bulk_read(24, 1.0) == b"abc"
    with pytest.raises(ConnectionResetError):
        transport.bulk_read(21, 1.0)
