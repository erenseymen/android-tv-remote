from types import SimpleNamespace

import pytest

from gnome_adb_tv_remote.core import adb_client
from gnome_adb_tv_remote.core.scrcpy_controller import (
    ScrcpyConnectionError,
    ScrcpyServerController,
    parse_server_version,
)

MISMATCH = "[server] ERROR: The server version ({}) does not match the client ({})\njava.lang.IllegalArgumentException"


def test_server_version():
    assert parse_server_version(MISMATCH.format("5.1", "5.2")) == "5.1"
    assert parse_server_version("[server] ERROR: Could not open the socket") is None
    assert parse_server_version("") is None


@pytest.fixture
def start(monkeypatch):
    """Connects to a TV whose server exits with the given outputs; returns the commands run there."""
    monkeypatch.setattr(ScrcpyServerController, "SCRCPY_VERSION", "5.2")
    monkeypatch.setattr(ScrcpyServerController, "_ensure_server_on_device", lambda self: None)

    def run(*outputs):
        commands, answers = [], list(outputs)

        class Client:
            _device = None

            def __init__(self, *args, **kwargs):
                pass

            def connect(self):
                pass

            def disconnect(self):
                pass

            def shell(self, command):
                commands.append(command.split("scrcpy.Server ")[1].split()[0])
                return SimpleNamespace(stdout=answers.pop(0))

        monkeypatch.setattr(adb_client, "AdbTcpClient", Client)
        adb = SimpleNamespace(host="tv", shell=lambda command: None)
        with pytest.raises(ScrcpyConnectionError) as error:
            ScrcpyServerController(adb).connect()
        return commands, str(error.value)

    return run


def test_other_version_is_tried_once(start):
    versions, error = start(MISMATCH.format("5.1", "5.2"), "Aborted")
    assert versions == ["5.2", "5.1"]
    assert "Aborted" in error
    assert ScrcpyServerController.SCRCPY_VERSION == "5.1"  # remembered for the next connection


def test_other_errors_are_not_retried(start):
    versions, error = start("Aborted")
    assert versions == ["5.2"]
    assert "Aborted" in error
