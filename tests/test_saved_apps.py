from gnome_adb_tv_remote.core.tv_apps import TvApp
from gnome_adb_tv_remote.ui.saved_apps import load_apps, load_pinned, save_apps, save_pinned

APPS = [TvApp("İnat BOX", "com.bp.box/.Main"), TvApp("YouTube", "com.google.android.youtube.tv/.Shell")]


class FakeSettings:
    def __init__(self, value="{}"):
        self.value = value
        self.writes = 0

    def get_string(self, _key):
        return self.value

    def set_string(self, _key, value):
        self.value = value
        self.writes += 1


def test_each_tv_has_its_own_list():
    settings = FakeSettings()
    save_apps(settings, "aa:bb", APPS)
    save_apps(settings, "192.0.2.1", APPS[:1])
    assert load_apps(settings, "aa:bb") == APPS
    assert load_apps(settings, "192.0.2.1") == APPS[:1]
    assert load_apps(settings, "other") == []


def test_an_unchanged_list_is_not_written_again():
    settings = FakeSettings()
    save_apps(settings, "aa:bb", APPS)
    save_apps(settings, "aa:bb", list(APPS))
    assert settings.writes == 1


def test_broken_settings_count_as_no_list():
    for value in ("", "nonsense", "[]", '{"aa:bb": 5}', '{"aa:bb": [["name"]]}', '{"aa:bb": null}'):
        assert load_apps(FakeSettings(value), "aa:bb") == []


def test_pinned_apps():
    settings = FakeSettings()
    assert load_pinned(settings, "aa:bb", "192.0.2.1") == []
    save_pinned(settings, "192.0.2.1", ["com.b", "com.a"])
    # The MAC address became known later
    assert load_pinned(settings, "aa:bb", "192.0.2.1") == ["com.b", "com.a"]
    save_pinned(settings, "aa:bb", [])
    assert load_pinned(settings, "aa:bb", "192.0.2.1") == []


def test_broken_pinned_settings_count_as_none():
    for value in ("", "nonsense", "[]", '{"aa:bb": 5}', '{"aa:bb": [1]}'):
        assert load_pinned(FakeSettings(value), "aa:bb", "192.0.2.1") == []
