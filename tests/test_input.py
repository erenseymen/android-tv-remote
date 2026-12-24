import struct
import threading

from gnome_adb_tv_remote.core.adb_input import AdbShellInput, text_command
from gnome_adb_tv_remote.core.atv_remote import AtvRemoteClient
from gnome_adb_tv_remote.core.protobuf_lite import Message
from gnome_adb_tv_remote.core.scrcpy_controller import pack_text


def test_ascii_text_is_typed():
    assert pack_text("hi") == struct.pack(">BI", 1, 2) + b"hi"


def test_other_text_is_pasted():
    data = "ışık 😀".encode()
    # type, sequence, paste, length
    assert pack_text("ışık 😀") == b"\x09" + bytes(8) + b"\x01" + struct.pack(">I", len(data)) + data


def test_text_command_quotes_and_skips_what_it_cannot_type():
    assert text_command("a b'$(x)") == "input text 'a%sb'\"'\"'$(x)'"
    assert text_command("ş\n") is None


class FakeAdb:
    def __init__(self):
        self.commands = []
        self.release = threading.Event()

    def shell(self, command):
        self.commands.append(command)
        self.release.wait(2)

    def disconnect(self):
        pass


def test_waiting_keys_share_one_command_and_keep_their_order():
    adb = FakeAdb()
    remote = AdbShellInput(adb)
    remote.send_keycode("KEYCODE_HOME")
    while not adb.commands:
        pass
    remote.send_keycode("KEYCODE_DPAD_UP")
    remote.send_keycode("KEYCODE_DPAD_DOWN")
    remote.send_text("x")
    remote.send_keycode("KEYCODE_BACK")
    assert remote.busy
    adb.release.set()
    remote._queue.join()
    assert adb.commands == ["input keyevent 3", "input keyevent 19 20", "input text x", "input keyevent 4"]
    assert not remote.busy
    remote.disconnect()


def test_pin_pairing_link_message():
    sent = []
    client = AtvRemoteClient("tv")
    client._send = sent.append
    client.open_link("https://example.com")
    assert Message(sent[0]).msg(90).str(1) == "https://example.com"
