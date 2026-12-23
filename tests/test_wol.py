import pytest

from gnome_adb_tv_remote.core.wol import magic_packet, parse_arp_table

TABLE = """\
IP address       HW type     Flags       HW address            Mask     Device
192.168.1.5      0x1         0x2         AA:bb:cc:00:11:22     *        wlan0
192.168.1.50     0x1         0x0         00:00:00:00:00:00     *        wlan0
"""


def test_arp_table():
    assert parse_arp_table(TABLE, "192.168.1.5") == "aa:bb:cc:00:11:22"
    assert parse_arp_table(TABLE, "192.168.1.50") is None  # incomplete entry
    assert parse_arp_table(TABLE, "192.168.1.6") is None


def test_magic_packet():
    packet = magic_packet("aa:bb:cc:00:11:22")
    assert packet == b"\xff" * 6 + bytes.fromhex("aabbcc001122") * 16
    with pytest.raises(ValueError):
        magic_packet("aa:bb")
