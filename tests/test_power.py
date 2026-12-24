import pytest

from gnome_adb_tv_remote.core.adb_client import parse_wakefulness


@pytest.mark.parametrize("dump, on", [
    ("  mWakefulness=Awake\n", True),
    ("  mWakefulness=Dreaming\n", True),
    ("  mWakefulness=Asleep\n", False),
    ("  mWakefulness=Dozing\n", False),
    ("", None),
])
def test_wakefulness(dump, on):
    assert parse_wakefulness(dump) is on
