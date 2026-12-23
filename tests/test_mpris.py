from unittest.mock import MagicMock

from gnome_adb_tv_remote.core.mpris_service import MprisService

PLAYER = "org.mpris.MediaPlayer2.Player"


def call(service, method):
    service._handle_method_call(None, "", "", PLAYER, method, None, MagicMock())


def test_play_pause_changes_the_state_once():
    service = MprisService(on_play_pause=lambda: service.set_playback_status("Paused"))
    service.set_playback_status("Playing")
    call(service, "PlayPause")
    assert service._playback_status == "Paused"


def test_controls_do_nothing_without_a_device():
    service = MprisService(on_play=lambda: None)
    call(service, "Play")
    assert service._playback_status == "Stopped"


def test_setting_the_volume_reaches_the_device():
    volumes = []
    service = MprisService(on_volume=volumes.append)
    service._set_property_value(PLAYER, "Volume", 0.5)
    assert volumes == []
    service.set_device_connected(True)
    service._set_property_value(PLAYER, "Volume", 1.5)
    assert volumes == [1.0]
