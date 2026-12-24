"""The parsers against dumpsys output of real devices.

tests/dumps/ has output of an Android 14 streaming box and an Android 8 TV.
Titles and names in it are made up; the rest is as the devices printed it.
"""

from pathlib import Path

import pytest

from gnome_adb_tv_remote.core.adb_client import (
    AdbTcpClient,
    ShellResult,
    parse_media_session_dump,
    parse_notification_text,
    parse_wakefulness,
)


def dump(name):
    return (Path(__file__).parent / "dumps" / f"{name}.txt").read_text(encoding="utf-8")


def client(**outputs):
    """A client whose shell answers "dumpsys <service>" with the given output."""
    adb = AdbTcpClient("tv")
    adb.shell = lambda command: ShellResult(stdout=outputs[command.split()[1].rstrip(";")])
    return adb


def test_playing_session_wins_over_bluetooth_in_error_state():
    info = client(media_session=dump("android14-media_session-youtube")).get_media_session_info()
    assert info.package_name == "com.google.android.youtube.tv"
    assert info.playback_state == "Playing"
    assert info.title == "Birds, Bees & Trees - Şehir Bahçesi - B12"
    assert info.artist == "Example Channel"
    assert info.album is None
    # Updated 10 s before the dump
    assert info.position_ms == 188429 + 10000


@pytest.mark.parametrize("new, old, expected", [
    ("PLAYING(3)", "3", "Playing"),
    ("BUFFERING(6)", "6", "Playing"),
    ("PAUSED(2)", "2", "Paused"),
])
def test_playback_state_of_new_and_old_android(new, old, expected):
    text = dump("android14-media_session-youtube")
    for state in (new, old):
        info = parse_media_session_dump(text.replace("state=PLAYING(3)", f"state={state}"))
        assert info.playback_state == expected


def test_position_of_a_paused_session_stands_still():
    text = dump("android14-media_session-youtube").replace("PLAYING(3)", "PAUSED(2)")
    assert parse_media_session_dump(text, now_ms=1265826800).position_ms == 188429


@pytest.mark.parametrize("device", ["android14", "android8"])
def test_no_media(device):
    assert client(media_session=dump(f"{device}-media_session-idle")).get_media_session_info() is None


def test_cast_session_takes_the_artist_from_the_notification():
    session = (
        dump("android14-media_session-youtube")
        .replace("com.google.android.youtube.tv", "com.google.android.apps.mediashell")
        .replace("Birds, Bees & Trees - Şehir Bahçesi - B12, Example Channel, null", "Example Song, null, null")
    )
    adb = client(media_session=session, notification=dump("android14-notification-cast"))
    info = adb.get_media_session_info()
    assert (info.title, info.artist) == ("Example Song", "Example Artist")


def test_notification_of_another_title_is_ignored():
    assert parse_notification_text(dump("android14-notification-cast"), "Another Song") is None


@pytest.mark.parametrize("device, volume", [
    ("android14", (5, 15, False)),  # hdmi; "Devices: hdmi(400)"
    ("android8", (28, 60, False)),  # speaker; no streamVolume
])
def test_volume(device, volume):
    assert client(audio=dump(f"{device}-audio")).get_volume_level() == volume


def test_muted():
    text = dump("android8-audio").replace("Muted: false", "Muted: true")
    assert client(audio=text).get_volume_level() == (28, 60, True)


def test_missing_volume_is_an_error():
    with pytest.raises(RuntimeError):
        client(audio="").get_volume_level()


@pytest.mark.parametrize("device, has_inputs", [("android14", False), ("android8", True)])
def test_only_the_tv_has_inputs(device, has_inputs):
    assert client(tv_input=dump(f"{device}-tv_input")).has_tv_input_support() is has_inputs


@pytest.mark.parametrize("device", ["android14", "android8"])  # screensaver, awake
def test_screen_is_on(device):
    assert parse_wakefulness(dump(f"{device}-power")) is True
