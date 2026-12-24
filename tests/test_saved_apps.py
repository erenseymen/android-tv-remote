from gnome_adb_tv_remote.core.tv_apps import TvApp
from gnome_adb_tv_remote.ui.saved_apps import load_apps, save_apps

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
